import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import career, career_admin, db
from app.auth import get_current_user


@pytest.fixture
def client_and_user(tmp_path, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "admin.db"))
    monkeypatch.delenv("MASTER_EMAIL", raising=False)
    monkeypatch.delenv("ADMIN_EMAILS", raising=False)
    db.init_db()
    with db.get_connection() as conn:
        conn.executemany("INSERT INTO users VALUES (?,?,?,?,?)", [
            (1, "master@example.com", "Master", "x", "now"),
            (2, "student@example.com", "Student", "x", "now"),
        ])
    app = FastAPI()
    app.include_router(career.router)
    app.include_router(career_admin.router)
    user = {"id": 1}
    app.dependency_overrides[get_current_user] = lambda: user
    with TestClient(app) as client:
        yield client, user


def put(client, kind, name, parent=None, position=1, archived=False):
    return client.put(f"/api/admin/career/{kind}/{name}", json={
        "title": name, "position": position, "parent_id": parent, "archived": archived,
    })


def draft(client, lesson, content):
    return client.post(f"/api/admin/career/lessons/{lesson}/revisions", json={"content": content})


def publish(client, lesson, revision):
    return client.post(f"/api/admin/career/lessons/{lesson}/revisions/{revision}/publish")


VALID = {"activities": [{"type": "type", "prompt": "Escreva olá", "answers": ["Hello"]}]}


def test_publicacao_e_ordem_protegem_apenas_sequencia_afetada(client_and_user):
    client, _ = client_and_user
    put(client, "levels", "a1")
    put(client, "units", "u1", "a1")
    put(client, "lessons", "l1", "u1", position=10)
    assert publish(client, "l1", draft(client, "l1", VALID).json()["id"]).status_code == 200
    client.post("/api/career/lessons/l1/start")
    put(client, "lessons", "late", "u1", position=20)
    later = draft(client, "late", VALID).json()["id"]
    assert publish(client, "late", later).status_code == 200
    assert put(client, "lessons", "late", "u1", position=30).status_code == 200
    put(client, "lessons", "early", "u1", position=1)
    early = draft(client, "early", VALID).json()["id"]
    assert publish(client, "early", early).status_code == 409
    assert client.post("/api/career/lessons/l1/start").status_code == 200
    assert put(client, "lessons", "late", "u1", position=2).status_code == 409
    with db.get_connection() as conn:
        assert conn.execute("SELECT published_revision_id FROM career_lessons WHERE id='early'").fetchone()[0] is None
        assert conn.execute("SELECT position FROM career_lessons WHERE id='late'").fetchone()[0] == 30
    assert client.post("/api/career/lessons/l1/answer", json={"activity_index": 0, "answer": "Hello"}).json()["completed"]
    assert publish(client, "early", early).status_code == 200


def test_publicar_escuta_prepara_audio_persistente(client_and_user, tmp_path, monkeypatch):
    from fastapi.responses import FileResponse
    client, _ = client_and_user
    put(client, "levels", "a1")
    put(client, "units", "u1", "a1")
    put(client, "lessons", "l1", "u1")
    lesson = {"activities": [{"type": "listen", "prompt": "Ouça e escreva.",
                               "audio_text": "Good morning", "answers": ["Good morning"]}]}
    revision = draft(client, "l1", lesson).json()["id"]
    voice = tmp_path / "source.wav"
    voice.write_bytes(b"som-preparado")
    calls = []
    def synthesize(*args):
        calls.append(1)
        return FileResponse(voice, media_type="audio/wav")
    monkeypatch.setattr(career.tts, "tts_endpoint", synthesize)
    assert publish(client, "l1", revision).status_code == 200
    voice.unlink()
    client.post("/api/career/lessons/l1/start")
    for _ in range(2):
        response = client.post("/api/career/lessons/l1/audio", json={"activity_index": 0})
        assert response.content == b"som-preparado"
    assert len(calls) == 1


def test_publicar_escuta_falha_sem_alterar_aula(client_and_user, monkeypatch):
    client, _ = client_and_user
    put(client, "levels", "a1")
    put(client, "units", "u1", "a1")
    put(client, "lessons", "l1", "u1")
    lesson = {"activities": [{"type": "listen", "prompt": "Ouça.",
                               "audio_text": "Hello", "answers": ["Hello"]}]}
    revision = draft(client, "l1", lesson).json()["id"]
    def unavailable(*args):
        raise RuntimeError("serviço indisponível")
    monkeypatch.setattr(career.career_audio, "audio", unavailable)
    assert publish(client, "l1", revision).status_code == 503
    with db.get_connection() as conn:
        assert conn.execute("SELECT published_revision_id FROM career_lessons WHERE id='l1'").fetchone()[0] is None


def test_crud_versoes_publicacao_e_acesso(client_and_user):
    client, user = client_and_user
    assert put(client, "levels", "a1").status_code == 200
    assert put(client, "units", "u1", "a1").status_code == 200
    assert put(client, "lessons", "l1", "u1").status_code == 200
    assert put(client, "lessons", "sem-pai", "inexistente").status_code == 404
    assert put(client, "levels", "id.invalido").status_code == 422
    assert client.get("/api/career").json()["lessons"] == []
    invalid = draft(client, "l1", {"activities": []}).json()["id"]
    assert publish(client, "l1", invalid).status_code == 409
    assert client.get("/api/career").json()["lessons"] == []
    original = draft(client, "l1", VALID).json()["id"]
    assert publish(client, "l1", original).status_code == 200
    assert client.get("/api/career").json()["lessons"][0]["status"] == "available"
    assert client.post("/api/career/lessons/l1/start").json()["activity"]["prompt"] == "Escreva olá"
    updated = draft(client, "l1", {"activities": [{"type": "type", "prompt": "Nova", "answers": ["new"]}]}).json()["id"]
    assert publish(client, "l1", updated).status_code == 200
    assert client.post("/api/career/lessons/l1/start").json()["activity"]["prompt"] == "Escreva olá"
    assert [r["id"] for r in client.get("/api/admin/career/lessons/l1/revisions").json()] == [updated, original, invalid]
    assert publish(client, "l1", 9999).status_code == 404
    assert put(client, "lessons", "l2", "u1", position=2).status_code == 200
    second = draft(client, "l2", VALID).json()["id"]
    assert publish(client, "l2", second).status_code == 200
    assert put(client, "levels", "a1", archived=True).status_code == 409
    assert put(client, "lessons", "l1", "u1", position=3).status_code == 409
    assert client.post("/api/career/lessons/l1/answer", json={"activity_index": 0, "answer": "Hello"}).json()["completed"]
    assert publish(client, "l2", second).status_code == 200
    assert put(client, "lessons", "l1", "u1", archived=True).status_code == 200
    assert client.get("/api/admin/career").json()["lessons"][0]["archived"] == 1
    with db.get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM career_progress WHERE lesson_id='l1'").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM career_revisions WHERE lesson_id='l1'").fetchone()[0] == 3
    user["id"] = 2
    assert client.get("/api/admin/career").status_code == 403
    assert draft(client, "l1", VALID).status_code == 403
    assert put(client, "levels", "a1").status_code == 403
    assert publish(client, "l1", original).status_code == 403


def test_versao_de_outra_aula_nao_pode_ser_publicada(client_and_user):
    client, _ = client_and_user
    put(client, "levels", "a1")
    put(client, "units", "u1", "a1")
    put(client, "lessons", "l1", "u1")
    put(client, "lessons", "l2", "u1")
    rev = draft(client, "l1", VALID).json()["id"]
    assert publish(client, "l2", rev).status_code == 404


def test_gestao_exige_autenticacao(tmp_path, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "anonymous.db"))
    db.init_db()
    app = FastAPI()
    app.include_router(career_admin.router)
    with TestClient(app) as client:
        assert client.get("/api/admin/career").status_code == 401
        assert put(client, "levels", "a1").status_code == 401
