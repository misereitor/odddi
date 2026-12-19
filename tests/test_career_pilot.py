import json

from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse
from fastapi.testclient import TestClient

from app import career, career_pilot, db
from app.auth import get_current_user


def test_todas_as_aulas_originais_fornecem_orientacao(tmp_path, monkeypatch):
    from app import career_expansion, career_sequence

    monkeypatch.setenv("DB_PATH", str(tmp_path / "all-lessons.db"))
    db.init_db()
    with db.get_connection() as conn:
        conn.execute("INSERT INTO users VALUES (1,'a@example.com','A','x','now')")
    career_pilot.seed_empty_catalog()
    career_pilot.install_next_levels()
    career_expansion.install()
    career_sequence.install()
    monkeypatch.setattr(career.stt, "stt_endpoint", lambda **kwargs: JSONResponse({"transcript": "How your name?"}))
    monkeypatch.setattr(career.career_practice_feedback, "feedback",
                        lambda prompt, answer, speech=False: "Orientação de fala" if speech else "Orientação de escrita")
    app = FastAPI()
    app.include_router(career.router)
    app.dependency_overrides[get_current_user] = lambda: {"id": 1}
    practice_types = set()
    with TestClient(app) as client:
        lessons = client.get("/api/career").json()["lessons"]
        assert len(lessons) == 12
        for lesson in lessons:
            lesson_id = lesson["id"]
            with db.get_connection() as conn:
                revision = conn.execute("SELECT published_revision_id FROM career_lessons WHERE id=?", (lesson_id,)).fetchone()[0]
                activities = career._content(conn, revision, lesson_id)
            assert client.post(f"/api/career/lessons/{lesson_id}/start").status_code == 200
            for index, activity in enumerate(activities):
                if activity["type"] == "speak":
                    response = client.post(f"/api/career/lessons/{lesson_id}/speak", data={"activity_index": index, "preview": "true"},
                                           files={"file": ("audio.webm", b"audio", "audio/webm")})
                    assert response.json()["feedback"] == "Orientação de fala"
                    assert client.post(f"/api/career/lessons/{lesson_id}/start").json()["activity_index"] == index
                    preview = response.json()
                    response = client.post(f"/api/career/lessons/{lesson_id}/speak/confirm",
                                           json={"activity_index": index, "answer": preview["transcript"],
                                                 "revision_id": preview["revision_id"], "run_id": preview["run_id"]})
                    practice_types.add("speak")
                else:
                    value = "My answer." if activity["type"] == "write" else activity["answers"][0]
                    response = client.post(f"/api/career/lessons/{lesson_id}/answer",
                                           json={"activity_index": index, "answer": value})
                    if activity["type"] == "write":
                        assert response.json()["feedback"] == "Orientação de escrita"
                        practice_types.add("write")
                    else:
                        assert response.json()["explanation"]
                assert response.status_code == 200
            assert response.json()["completed"]
    assert practice_types == {"speak", "write"}


def test_feedback_indisponivel_nao_inventa_correcao(monkeypatch):
    from app import career_practice_feedback
    def unavailable(*args, **kwargs):
        raise RuntimeError("indisponível")
    monkeypatch.setattr(career_practice_feedback.llm, "call_llm_chat", unavailable)
    assert career_practice_feedback.feedback("Diga seu nome", "How your name?", speech=True) is None


def test_piloto_sequencia_fala_escrita_e_retomada(tmp_path, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "pilot.db"))
    db.init_db()
    with db.get_connection() as conn:
        conn.execute("INSERT INTO users VALUES (1,'a@example.com','A','x','now')")
    assert career_pilot.seed_empty_catalog()
    assert not career_pilot.seed_empty_catalog()
    app = FastAPI()
    app.include_router(career.router)
    app.dependency_overrides[get_current_user] = lambda: {"id": 1}
    calls = []
    def transcribe(**kwargs):
        calls.append(kwargs["file"].filename)
        return JSONResponse({"transcript": "Hello, I'm Ana"})
    monkeypatch.setattr(career.stt, "stt_endpoint", transcribe)
    feedback_calls = []
    def guidance(prompt, answer, speech=False):
        feedback_calls.append((prompt, answer, speech))
        return "Explicação para esta prática."
    monkeypatch.setattr(career.career_practice_feedback, "feedback", guidance)
    examples = []
    def make_example(prompt):
        examples.append(prompt)
        return "Hello, my name is Ana."
    monkeypatch.setattr(career.career_practice_feedback, "example", make_example)
    sound = tmp_path / "voice.wav"
    sound.write_bytes(b"audio-de-exemplo")
    voices = []
    def synthesize(*args):
        voices.append(1)
        return FileResponse(sound, media_type="audio/wav")
    monkeypatch.setattr(career.tts, "tts_endpoint", synthesize)
    with TestClient(app) as client:
        assert [l["status"] for l in client.get("/api/career").json()["lessons"]] == ["available", "locked"]
        first, second = "pilot-greetings", "pilot-meeting"
        assert client.post(f"/api/career/lessons/{second}/start").status_code == 403
        client.post(f"/api/career/lessons/{first}/start")
        for index, answer in enumerate(["Hello", "Hi"]):
            assert client.post(f"/api/career/lessons/{first}/answer", json={"activity_index": index, "answer": answer}).json()["correct"]
        assert client.post(f"/api/career/lessons/{first}/answer", json={"activity_index": 2, "answer": "fake"}).status_code == 409
        result = client.post(f"/api/career/lessons/{first}/speak", data={"activity_index": 2, "preview": "true"},
                             files={"file": ("audio.webm", b"audio", "audio/webm")})
        assert result.status_code == 200
        assert result.json()["transcript"] == "Hello, I'm Ana"
        assert result.json()["feedback"] == "Explicação para esta prática."
        assert feedback_calls[-1][1:] == ("Hello, I'm Ana", True)
        assert client.post(f"/api/career/lessons/{first}/start").json()["activity_index"] == 2
        example_url = f"/api/career/lessons/{first}/speak/example"
        assert client.post(example_url, json={"activity_index": 2}).json()["example"] == "Hello, my name is Ana."
        assert client.post(example_url, json={"activity_index": 2}).status_code == 200
        assert client.post(example_url + "?audio=true", json={"activity_index": 2}).content == b"audio-de-exemplo"
        assert client.post(example_url + "?audio=true", json={"activity_index": 2}).content == b"audio-de-exemplo"
        assert len(examples) == 1 and len(voices) == 1
        assert client.post(f"/api/career/lessons/{first}/speak/confirm",
                           json={"activity_index": 2, "answer": result.json()["transcript"],
                                 "revision_id": result.json()["revision_id"], "run_id": result.json()["run_id"]}).json()["evaluation"] == "practice"
        assert client.post(f"/api/career/lessons/{first}/start").json()["activity_index"] == 3
        assert client.post(f"/api/career/lessons/{first}/speak", data={"activity_index": 2},
                           files={"file": ("audio.webm", b"audio", "audio/webm")}).status_code == 409
        assert len(calls) == 1
        assert client.post(f"/api/career/lessons/{first}/answer", json={"activity_index": 3, "answer": "   "}).status_code == 422
        result = client.post(f"/api/career/lessons/{first}/answer", json={"activity_index": 3, "answer": "My name is Ana."}).json()
        assert result["completed"] and result["evaluation"] == "practice"
        assert result["feedback"] == "Explicação para esta prática."
        assert feedback_calls[-1][1:] == ("My name is Ana.", False)
        assert client.post(f"/api/career/lessons/{second}/start").status_code == 200
    with db.get_connection() as conn:
        assert [r[0] for r in conn.execute("SELECT kind FROM career_practice_attempts ORDER BY id")] == ["speak", "write"]
        assert conn.execute("SELECT COUNT(*) FROM career_attempts").fetchone()[0] == 2


def test_piloto_nao_altera_catalogo_existente(tmp_path, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "existing.db"))
    db.init_db()
    with db.get_connection() as conn:
        conn.execute("INSERT INTO career_levels(id,title,position,archived) VALUES ('existing','Editado',1,1)")
    assert not career_pilot.seed_empty_catalog()
    with db.get_connection() as conn:
        assert [tuple(row) for row in conn.execute("SELECT id,title,archived FROM career_levels")] == [("existing", "Editado", 1)]
        assert conn.execute("SELECT COUNT(*) FROM career_lessons").fetchone()[0] == 0


def test_fala_vazia_ou_erro_nao_avanca(tmp_path, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "empty.db"))
    db.init_db()
    with db.get_connection() as conn:
        conn.execute("INSERT INTO users VALUES (1,'a@example.com','A','x','now')")
    career_pilot.seed_empty_catalog()
    app = FastAPI()
    app.include_router(career.router)
    app.dependency_overrides[get_current_user] = lambda: {"id": 1}
    monkeypatch.setattr(career.stt, "stt_endpoint", lambda **kwargs: JSONResponse({"transcript": ""}))
    with TestClient(app) as client:
        url = "/api/career/lessons/pilot-greetings"
        client.post(url + "/start")
        for index, answer in enumerate(["Hello", "Hi"]):
            client.post(url + "/answer", json={"activity_index": index, "answer": answer})
        assert client.post(url + "/speak", data={"activity_index": 2},
                           files={"file": ("audio.webm", b"audio", "audio/webm")}).status_code == 422
        assert client.post(url + "/start").json()["activity_index"] == 2


def test_niveis_adicionais_no_fim_sem_mudar_aula_ativa(tmp_path, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "levels.db"))
    db.init_db()
    with db.get_connection() as conn:
        conn.execute("INSERT INTO users VALUES (1,'a@example.com','A','x','now')")
    assert career_pilot.seed_empty_catalog()
    app = FastAPI()
    app.include_router(career.router)
    app.dependency_overrides[get_current_user] = lambda: {"id": 1}
    with TestClient(app) as client:
        client.post("/api/career/lessons/pilot-greetings/start")
        with db.get_connection() as conn:
            conn.execute("UPDATE career_lessons SET title='Título editado' WHERE id='pilot-greetings'")
            original = tuple(conn.execute("SELECT revision_id,cursor,completed_at FROM career_progress").fetchone())
        assert career_pilot.install_next_levels()
        assert not career_pilot.install_next_levels()
        lessons = client.get("/api/career").json()["lessons"]
        assert [lesson["level_title"] for lesson in lessons] == ["A1", "A1", "A2", "B1", "B2", "C1"]
        assert [lesson["status"] for lesson in lessons] == ["available", "locked", "locked", "locked", "locked", "locked"]
        assert lessons[0]["title"] == "Título editado"
        assert client.post("/api/career/lessons/original-1-a2-lesson/start").status_code == 403
        with db.get_connection() as conn:
            assert tuple(conn.execute("SELECT revision_id,cursor,completed_at FROM career_progress").fetchone()) == original
            assert conn.execute("SELECT COUNT(*) FROM career_content_packs").fetchone()[0] == 1
            for lesson in lessons:
                row = conn.execute("SELECT published_revision_id FROM career_lessons WHERE id=?", (lesson["id"],)).fetchone()
                assert len(career._content(conn, row[0], lesson["id"])) == 4
        assert client.post("/api/career/lessons/pilot-greetings/start").json()["activity_index"] == 0


def test_pacote_nao_modifica_catalogo_proprio_nem_colisao(tmp_path, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "custom.db"))
    db.init_db()
    assert not career_pilot.install_next_levels()
    career_pilot.seed_empty_catalog()
    with db.get_connection() as conn:
        conn.execute("INSERT INTO career_levels(id,title,position) VALUES ('original-1-a2','Meu nível',100)")
    assert not career_pilot.install_next_levels()
    with db.get_connection() as conn:
        assert conn.execute("SELECT title FROM career_levels WHERE id='original-1-a2'").fetchone()[0] == "Meu nível"
        assert conn.execute("SELECT COUNT(*) FROM career_content_packs").fetchone()[0] == 0
