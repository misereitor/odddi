import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import career, db
from app.auth import get_current_user


@pytest.fixture
def setup_career(tmp_path, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "career.db"))
    monkeypatch.setattr(career.career_diagnosis, "contextual_feedback", lambda *args: None)
    db.init_db()
    with db.get_connection() as conn:
        conn.executemany(
            "INSERT INTO users(id,email,nome,senha_hash,criado_em) VALUES (?,?,?,?,?)",
            [(1, "a@example.com", "A", "x", "now"), (2, "b@example.com", "B", "x", "now")],
        )
        conn.execute("INSERT INTO career_levels(id,title,position) VALUES ('a1','A1',1)")
        conn.execute("INSERT INTO career_units(id,level_id,title,position) VALUES ('u1','a1','Unit',1)")
        content = json.dumps({"activities": [
            {"type": "choice", "prompt": "Hello?", "options": ["Hi", "Bye"], "answers": ["Hi"],
             "explanation": "Hi significa olá e é uma saudação."},
            {"type": "type", "prompt": "Write hello", "answers": ["Hello"],
             "explanation": "Hello significa olá e é uma saudação."},
        ]})
        for position in (1, 2):
            lesson = f"l{position}"
            conn.execute("INSERT INTO career_lessons(id,unit_id,title,position) VALUES (?,?,?,?)",
                         (lesson, "u1", lesson, position))
            revision = conn.execute(
                "INSERT INTO career_revisions(lesson_id,content_json,created_at) VALUES (?,?,?)",
                (lesson, content, "now"),
            ).lastrowid
            conn.execute("UPDATE career_lessons SET published_revision_id = ? WHERE id = ?", (revision, lesson))
    app = FastAPI()
    app.include_router(career.router)
    user = {"id": 1}
    app.dependency_overrides[get_current_user] = lambda: user
    with TestClient(app) as client:
        yield client, user


def test_sequencia_retentativa_e_isolamento(setup_career):
    client, user = setup_career
    assert [x["status"] for x in client.get("/api/career").json()["lessons"]] == ["available", "locked"]
    assert client.post("/api/career/lessons/l2/start").status_code == 403
    assert client.post("/api/career/lessons/l2/answer", json={"activity_index": 0, "answer": "Hi"}).status_code == 403
    first = client.post("/api/career/lessons/l1/start").json()
    assert first["activity_index"] == 0
    assert "answers" not in first["activity"]
    wrong = client.post("/api/career/lessons/l1/answer", json={"activity_index": 0, "answer": "Bye"}).json()
    assert wrong["correct"] is False and wrong["activity_index"] == 0
    right = client.post("/api/career/lessons/l1/answer", json={"activity_index": 0, "answer": "hi"}).json()
    assert right["correct"] is True and right["activity_index"] == 1
    assert client.post("/api/career/lessons/l1/answer", json={"activity_index": 0, "answer": "Hi"}).status_code == 409
    assert client.post("/api/career/lessons/l1/start").json()["activity_index"] == 1
    assert client.post("/api/career/lessons/l1/answer", json={"activity_index": 1, "answer": "hello"}).json()["completed"]
    assert client.post("/api/career/lessons/l2/start").status_code == 200
    user["id"] = 2
    assert client.post("/api/career/lessons/l2/start").status_code == 403
    assert client.post("/api/career/lessons/l1/start").json()["activity_index"] == 0


def test_ajuda_nao_avanca_nem_desbloqueia(setup_career):
    client, user = setup_career
    assert client.post("/api/career/lessons/l2/help", json={"activity_index": 0}).status_code == 403
    assert client.post("/api/career/lessons/l1/help", json={"activity_index": 0}).status_code == 409
    client.post("/api/career/lessons/l1/start")
    wrong = client.post("/api/career/lessons/l1/answer", json={"activity_index": 0, "answer": "Bye"}).json()
    assert wrong["hint"] and "answers" not in wrong["activity"]
    assert client.post("/api/career/lessons/l1/help", json={"activity_index": 1}).status_code == 409
    assert client.post("/api/career/lessons/l1/help", json={"activity_index": 0}).json()["answer"] == "Hi"
    assert client.post("/api/career/lessons/l1/start").json()["activity_index"] == 0
    assert client.post("/api/career/lessons/l2/start").status_code == 403
    user["id"] = 2
    assert client.post("/api/career/lessons/l1/help", json={"activity_index": 0}).status_code == 409


def test_diagnostico_compara_sem_avancar(setup_career):
    client, user = setup_career
    payload = {"activity_index": 1, "answer": "Helo"}
    assert client.post("/api/career/lessons/l2/diagnose", json=payload).status_code == 403
    assert client.post("/api/career/lessons/l1/diagnose", json=payload).status_code == 409
    client.post("/api/career/lessons/l1/start")
    assert client.post("/api/career/lessons/l1/diagnose", json={"activity_index": 0, "answer": "Bye"}).status_code == 200
    client.post("/api/career/lessons/l1/answer", json={"activity_index": 0, "answer": "Hi"})
    result = client.post("/api/career/lessons/l1/diagnose", json=payload).json()
    assert result["answer"] == "Hello" and "Helo" in result["details"][0]
    assert client.post("/api/career/lessons/l1/start").json()["activity_index"] == 1
    assert client.post("/api/career/lessons/l2/start").status_code == 403
    user["id"] = 2
    assert client.post("/api/career/lessons/l1/diagnose", json=payload).status_code == 409


def test_diagnostico_exemplo_e_variantes():
    from app.career_diagnosis import diagnose

    result = diagnose("nici too mit you", ["Nice to meet you"])
    assert result["answer"] == "Nice to meet you"
    assert len(result["details"]) == 4
    assert "nice" in result["details"][0]
    assert "também" in result["details"][1]
    assert "duas letras" in result["details"][2]
    assert "corresponde" in result["details"][3]
    assert "Faltou" in diagnose("hello", ["hello there"])["details"][-1]
    assert "a mais" in diagnose("hello there", ["hello"])["details"][-1]
    assert diagnose("hello there", ["good morning", "Hello there"])["answer"] == "Hello there"


def test_analise_simples_usa_gabarito_sem_ia(setup_career, monkeypatch):
    client, _ = setup_career
    def forbid_ai(*args):
        pytest.fail("A análise simples não deve chamar a IA")
    monkeypatch.setattr(career.career_diagnosis, "contextual_feedback", forbid_ai)
    client.post("/api/career/lessons/l1/start")
    result = client.post("/api/career/lessons/l1/diagnose",
                         json={"activity_index": 0, "answer": "Bye"}).json()
    assert result["feedback"] == "A resposta correta é: Hi. Hi significa olá e é uma saudação."
    assert result["feedback_source"] == "local"
    client.post("/api/career/lessons/l1/answer", json={"activity_index": 0, "answer": "Hi"})
    result = client.post("/api/career/lessons/l1/diagnose",
                         json={"activity_index": 1, "answer": "helo"}).json()
    assert result["feedback"] == "A resposta correta é: Hello. Hello significa olá e é uma saudação."
    assert result["feedback_source"] == "local"
    assert client.post("/api/career/lessons/l1/start").json()["activity_index"] == 1
    simple = career.career_diagnosis.simple_feedback
    activity = {"type": "type", "answers": ["have", "eat"]}
    explanation = "Em “have breakfast”, “have” significa tomar ou fazer uma refeição."
    assert simple(activity, "hevi", explanation) == f"Respostas aceitas: have, eat. {explanation}"
    assert simple(activity, "eat", explanation) == f"Sua resposta está correta. {explanation}"
    assert simple(activity, "hevi", None) is None
    assert simple({"type": "listen", "answers": ["Nice to meet you"]}, "nici too mit you", explanation) is None


def test_analise_envia_contexto_e_falha_segura(monkeypatch):
    from app.career_diagnosis import contextual_feedback
    captured = []
    def call(messages, **kwargs):
        captured.extend(messages)
        return "Não é m. Use have: em have breakfast significa tomar café da manhã."
    monkeypatch.setattr(career.career_diagnosis.llm, "call_llm_chat", call)
    activity = {"type": "type", "prompt": "I ___ breakfast (tomo café)", "answers": ["have"]}
    result = contextual_feedback(activity, "m", "Have breakfast significa tomar café da manhã.")
    assert "have" in result and "café" in result
    data = json.loads(captured[1]["content"])
    assert data["pergunta"] == activity["prompt"]
    assert data["resposta_do_aluno"] == "m" and data["respostas_aceitas"] == ["have"]
    def unavailable(*args, **kwargs):
        raise RuntimeError("indisponível")
    monkeypatch.setattr(career.career_diagnosis.llm, "call_llm_chat", unavailable)
    assert contextual_feedback(activity, "m", "Have breakfast significa tomar café da manhã.") is None


def test_explicacoes_cobrem_atividades_originais_sem_atribuir_sentido_a_edicoes():
    from app import career_expansion, career_guidance, career_pilot, career_sequence

    groups = ([lesson[2] for lesson in career_pilot.LESSONS]
              + [lesson[4] for lesson in career_pilot.NEXT_LEVELS]
              + [lesson[4] for lesson in career_expansion.LESSONS]
              + [career_sequence.C2_ACTIVITIES])
    for group in groups:
        for activity in group:
            if activity["type"] in ("choice", "type", "listen"):
                assert career_guidance.explanation(activity)
            if activity["type"] == "choice":
                for option in activity["options"]:
                    if option not in activity["answers"]:
                        assert option in career_guidance.DISTRACTOR_FEEDBACK
                        assert career_guidance.hint(activity, option) == career_guidance.CONTEXT_FEEDBACK.get(
                            (activity["prompt"], option), career_guidance.DISTRACTOR_FEEDBACK[option])
    edited = {"type": "type", "prompt": "Outro contexto", "answers": ["have"]}
    assert career_guidance.explanation(edited) is None
    edited["explanation"] = "Explicação escrita pela professora."
    assert career_guidance.explanation(edited) == edited["explanation"]
    custom = {"type": "choice", "prompt": "Teste", "options": ["certa", "errada"],
              "answers": ["certa"], "hint": "Dica geral", "option_feedback": {"errada": "Dica específica"}}
    assert career_guidance.hint(custom, "errada") == "Dica específica"
    assert career_guidance.hint(custom, "outra") == "Dica geral"


def test_revisao_iniciada_e_preservada(setup_career):
    client, _ = setup_career
    client.post("/api/career/lessons/l1/start")
    with db.get_connection() as conn:
        revision = conn.execute(
            "INSERT INTO career_revisions(lesson_id,content_json,created_at) VALUES (?,?,?)",
            ("l1", json.dumps({"activities": [{"type": "type", "prompt": "Novo", "answers": ["new"]}]}), "now"),
        ).lastrowid
        conn.execute("UPDATE career_lessons SET published_revision_id = ? WHERE id = 'l1'", (revision,))
    assert client.post("/api/career/lessons/l1/start").json()["activity"]["prompt"] == "Hello?"
    assert client.post("/api/career/lessons/l1/answer", json={"activity_index": 0, "answer": "Hi"}).json()["correct"]


def test_repeticao_retomavel_preserva_conclusao_e_isolamento(setup_career):
    client, user = setup_career
    assert client.post("/api/career/lessons/l1/start?replay=true").status_code == 409


    client.post("/api/career/lessons/l1/start")
    for index, answer in enumerate(["Hi", "Hello"]):
        client.post("/api/career/lessons/l1/answer", json={"activity_index": index, "answer": answer})
    with db.get_connection() as conn:
        original = tuple(conn.execute("SELECT revision_id,cursor,completed_at FROM career_progress WHERE user_id=1 AND lesson_id='l1'").fetchone())
    first = client.post("/api/career/lessons/l1/start?replay=true").json()
    assert first["activity_index"] == 0 and first["replay"]
    assert not client.post("/api/career/lessons/l1/answer?replay=true", json={"activity_index": 0, "answer": "Bye"}).json()["correct"]
    client.post("/api/career/lessons/l1/answer?replay=true", json={"activity_index": 0, "answer": "Hi"})
    assert client.post("/api/career/lessons/l1/start?replay=true").json()["activity_index"] == 1
    assert client.get("/api/career").json()["lessons"][1]["status"] == "available"
    assert client.post("/api/career/lessons/l1/answer?replay=true", json={"activity_index": 1, "answer": "Hello"}).json()["completed"]
    assert client.post("/api/career/lessons/l1/start?replay=true").json()["activity_index"] == 0
    with db.get_connection() as conn:
        assert tuple(conn.execute("SELECT revision_id,cursor,completed_at FROM career_progress WHERE user_id=1 AND lesson_id='l1'").fetchone()) == original
        assert conn.execute("SELECT COUNT(*) FROM career_replay_attempts").fetchone()[0] == 3
        assert conn.execute("SELECT COUNT(*) FROM career_attempts").fetchone()[0] == 2
    user["id"] = 2
    assert client.post("/api/career/lessons/l1/start?replay=true").status_code == 409


def test_repeticao_congela_versao_e_escuta(setup_career, monkeypatch):
    from fastapi.responses import Response
    client, _ = setup_career
    client.post("/api/career/lessons/l1/start")
    for index, answer in enumerate(["Hi", "Hello"]):
        client.post("/api/career/lessons/l1/answer", json={"activity_index": index, "answer": answer})
    with db.get_connection() as conn:
        content = {"activities": [{"type": "listen", "prompt": "Ouça", "audio_text": "Hello",
                                   "answers": ["Hello"]}]}
        rev = conn.execute("INSERT INTO career_revisions(lesson_id,content_json,created_at) VALUES (?,?,?)",
                           ("l1", json.dumps(content), "now")).lastrowid
        conn.execute("UPDATE career_lessons SET published_revision_id=? WHERE id='l1'", (rev,))
    assert client.post("/api/career/lessons/l1/start?replay=true").json()["activity"]["type"] == "listen"
    with db.get_connection() as conn:
        conn.execute("UPDATE career_lessons SET published_revision_id=(SELECT MIN(id) FROM career_revisions WHERE lesson_id='l1') WHERE id='l1'")
    monkeypatch.setattr(career.tts, "tts_endpoint", lambda payload, user: Response(content=payload.text))
    assert client.post("/api/career/lessons/l1/audio?replay=true", json={"activity_index": 0}).content == b"Hello"
    assert client.post("/api/career/lessons/l1/answer?replay=true", json={"activity_index": 0, "answer": "Hello"}).json()["completed"]
    assert client.post("/api/career/lessons/l1/start?replay=true").json()["activity"]["type"] == "choice"


def test_migracao_preserva_dados_e_e_idempotente(setup_career):
    with db.get_connection() as conn:
        conn.execute("UPDATE users SET nome = 'Preservado' WHERE id = 1")
        conn.execute("PRAGMA user_version = 10")
    db.init_db()
    db.init_db()
    with db.get_connection() as conn:
        assert conn.execute("SELECT nome FROM users WHERE id = 1").fetchone()[0] == "Preservado"
        assert conn.execute("SELECT COUNT(*) FROM career_lessons").fetchone()[0] == 2
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 12
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []


def test_migracao_de_v10_preserva_progresso_legado(tmp_path, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "legacy.db"))
    db.init_db()
    with db.get_connection() as conn:
        conn.execute("INSERT INTO users VALUES (1, 'a@example.com', 'A', 'x', 'now')")
        conn.execute(
            "INSERT INTO user_learning(user_id,nivel,meta_dia_min,criado_em,atualizado_em) VALUES (1,'B1',30,'now','now')"
        )
        for table in ("career_attempts", "career_progress", "career_lessons", "career_revisions", "career_units", "career_levels"):
            conn.execute(f"DROP TABLE {table}")
        conn.execute("PRAGMA user_version = 10")
    db.init_db()
    db.init_db()
    with db.get_connection() as conn:
        assert tuple(conn.execute("SELECT nivel,meta_dia_min FROM user_learning WHERE user_id = 1").fetchone()) == ("B1", 30)
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 12
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []


def test_rotas_exigem_sessao(tmp_path, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "auth.db"))
    db.init_db()
    app = FastAPI()
    app.include_router(career.router)
    with TestClient(app) as client:
        assert client.get("/api/career").status_code == 401
        assert client.post("/api/career/lessons/l1/start").status_code == 401
        assert client.post("/api/career/lessons/l1/answer", json={"activity_index": 0, "answer": "Hi"}).status_code == 401


def test_escuta_nao_expoe_transcricao_e_exige_atividade_atual(setup_career, monkeypatch):
    from fastapi.responses import Response

    client, _ = setup_career
    with db.get_connection() as conn:
        content = {"activities": [{"type": "listen", "prompt": "Ouça e escreva", "audio_text": "Hello there", "answers": ["Hello there"]}]}
        revision = conn.execute("INSERT INTO career_revisions(lesson_id,content_json,created_at) VALUES (?,?,?)",
                                ("l1", json.dumps(content), "now")).lastrowid
        conn.execute("UPDATE career_lessons SET published_revision_id=? WHERE id='l1'", (revision,))
    called = []
    def fake_tts(payload, user):
        called.append((payload.text, user["id"]))
        return Response(b"audio", media_type="audio/wav")
    monkeypatch.setattr(career.tts, "tts_endpoint", fake_tts)
    assert client.post("/api/career/lessons/l1/audio", json={"activity_index": 0}).status_code == 409
    state = client.post("/api/career/lessons/l1/start").json()
    assert "Hello there" not in json.dumps(state)
    assert client.post("/api/career/lessons/l1/audio", json={"activity_index": 1}).status_code == 409
    response = client.post("/api/career/lessons/l1/audio", json={"activity_index": 0})
    assert response.content == b"audio" and called == [("Hello there", 1)]
    assert client.post("/api/career/lessons/l1/answer", json={"activity_index": 0, "answer": "Hello there"}).json()["completed"]
    assert client.post("/api/career/lessons/l1/audio", json={"activity_index": 0}).status_code == 409


def test_escuta_sem_audio_nao_e_iniciada(setup_career):
    client, _ = setup_career
    with db.get_connection() as conn:
        content = {"activities": [{"type": "listen", "prompt": "Ouça", "answers": ["Hello"]}]}
        revision = conn.execute("INSERT INTO career_revisions(lesson_id,content_json,created_at) VALUES (?,?,?)",
                                ("l1", json.dumps(content), "now")).lastrowid
        conn.execute("UPDATE career_lessons SET published_revision_id=? WHERE id='l1'", (revision,))
    assert client.post("/api/career/lessons/l1/start").status_code == 409
