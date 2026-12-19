"""Testes do Todo 4 (plano l.129-137): tutor conversacional + CEFR.

LLM mock = tests/mock_llm_server.py (HTTP real local em thread, porta
efemera, zero GPU). Cada teste usa DB temporario via DB_PATH e o mock
via env LLM_BASE_URL (lida por app/tutor.py a cada chamada).
"""

import importlib.util
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
from fastapi.testclient import TestClient

from app import auth, db, tutor
from app.main import app

# Importa o mock server a partir do path (tests/ nao e pacote).
_mock_path = Path(__file__).resolve().parent / "mock_llm_server.py"
_spec = importlib.util.spec_from_file_location("mock_llm_server", _mock_path)
mock_llm_server = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mock_llm_server)

CURRICULUM = json.loads(
    (Path(__file__).resolve().parent.parent / "app" / "curriculum.json").read_text(
        encoding="utf-8"
    )
)

PT_MARKERS = ("passado", "ontem", "português", "portugues", " vira ", " está", "esta ")


@pytest.fixture()
def db_file(tmp_path, monkeypatch):
    path = tmp_path / "test.db"
    monkeypatch.setenv("DB_PATH", str(path))
    monkeypatch.setenv("ALLOW_REGISTRATION", "1")
    monkeypatch.setenv("LLM_WARMUP", "0")  # contagem do mock nao pode sofrer com warmup
    monkeypatch.delenv("TUTOR_NAME", raising=False)
    db.init_db()
    auth.reset_rate_limits()
    yield path
    auth.reset_rate_limits()


@pytest.fixture()
def mock_llm(tmp_path, monkeypatch):
    log_path = tmp_path / "mock_llm_last_request.json"
    server, base_url = mock_llm_server.start_mock_llm(
        mode="valid", log_path=str(log_path)
    )
    monkeypatch.setenv("LLM_BASE_URL", base_url)
    monkeypatch.setenv("TUTOR_MODEL", "mock-model")
    monkeypatch.setenv("MOCK_LLM_LOG", str(log_path))
    yield server
    server.shutdown()
    server.server_close()


@pytest.fixture()
def client(db_file, mock_llm):
    with TestClient(app) as c:
        yield c


def _register(client, email="ana@example.com", senha="senha-forte-1", nome="Ana"):
    resp = client.post(
        "/api/auth/register", json={"nome": nome, "email": email, "senha": senha}
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def _switch_to_b(client):
    client.post("/api/auth/logout")
    return _register(client, email="bia@example.com", nome="Bia")


def _perfect_answers():
    answers = []
    for task in CURRICULUM["placement"]:
        if task["kind"] == "choice":
            answers.append({"id": task["id"], "value": task["answer"]})
        elif task["id"] == "p7":
            answers.append(
                {"id": task["id"], "value": "Yesterday I went to school and was happy."}
            )
        else:
            answers.append(
                {
                    "id": task["id"],
                    "value": "Although it is hard, I learn English because it is useful.",
                }
            )
    return answers


def _log_text(server):
    if server.log_path and Path(server.log_path).exists():
        return Path(server.log_path).read_text(encoding="utf-8")
    return json.dumps(server.last_request or {})


# --------------------------------------------------------------------- chat


def test_chat_valid_reply_en_correction_pt_and_persisted(client):
    ana = _register(client)
    resp = client.post("/api/chat", json={"message_en": "I go yesterday to school"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    # reply_en em EN; PT so no campo de explicacao.
    assert body["reply_en"]
    assert all(ch.isascii() for ch in body["reply_en"])
    assert "passado" not in body["reply_en"].lower()
    assert body["correction"] is not None
    assert "went" in body["correction"]["corrected"]
    expl = body["correction"]["explanation_pt"].lower()
    assert "passado" in expl
    assert any(m in expl for m in PT_MARKERS)
    # Persistido: user + assistant c/ correction_json e text_pt_explicacao.
    msgs = client.get(f"/api/sessions/{body['session_id']}/messages").json()
    assert [m["role"] for m in msgs] == ["user", "assistant"]
    assert msgs[0]["text_en"] == "I go yesterday to school"
    assert msgs[1]["id"] == body["assistant_message_id"]
    assert msgs[1]["text_en"] == body["reply_en"]
    assert msgs[1]["correction_json"] == body["correction"]
    assert msgs[1]["text_pt_explicacao"] == body["correction"]["explanation_pt"]
    progress = client.get("/api/progress").json()
    assert progress["total_correcoes"] >= 1


def test_chat_new_vocab_becomes_due(client):
    _register(client)
    resp = client.post("/api/chat", json={"message_en": "I go yesterday to school"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["new_vocab"], "mock valid deve trazer new_vocab"
    due = client.get("/api/vocab/due").json()
    due_en = {v["en"].lower() for v in due}
    for item in body["new_vocab"]:
        assert item["en"].lower() in due_en


def test_chat_invalid_json_once_retry_recovers(client, mock_llm):
    _register(client)
    mock_llm.set_mode("invalid_once")
    resp = client.post("/api/chat", json={"message_en": "I go yesterday to school"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert mock_llm.request_count == 2  # lixo 1x + retry valido
    assert body["correction"] is not None
    assert "went" in body["correction"]["corrected"]
    assert "passado" in body["correction"]["explanation_pt"].lower()


def test_chat_invalid_always_fallback_200_nothing_broken(client, mock_llm):
    _register(client)
    mock_llm.set_mode("invalid_always")
    resp = client.post("/api/chat", json={"message_en": "Hello there"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert mock_llm.request_count == 2  # tentou + 1 retry, desistiu sem 500
    assert body["correction"] is None
    assert body["new_vocab"] == []
    # Fallback AMIGAVEL (todo 10): o aluno NUNCA ve o JSON cru do
    # modelo — o texto devolvido e o fallback, e o turno nao se perde.
    assert body["reply_en"] == tutor.FALLBACK_AMIGAVEL
    assert mock_llm_server.GARBAGE not in body["reply_en"]
    msgs = client.get(f"/api/sessions/{body['session_id']}/messages").json()
    assert [m["role"] for m in msgs] == ["user", "assistant"]
    assert msgs[1]["text_en"] == tutor.FALLBACK_AMIGAVEL
    assert msgs[1]["correction_json"] is None


def test_chat_connection_down_502_pt_br(client, monkeypatch):
    _register(client)
    monkeypatch.setenv("LLM_BASE_URL", "http://127.0.0.1:1")
    resp = client.post("/api/chat", json={"message_en": "Hello"})
    assert resp.status_code == 502, resp.text
    assert "tutora" in resp.json()["detail"].lower()
    # Nada salvo: nenhuma sessao/msg criada pela chamada frustrada.
    assert client.get("/api/sessions").json() == []


def test_chat_without_login_401(client):
    resp = client.post("/api/chat", json={"message_en": "Hello"})
    assert resp.status_code == 401
    assert client.post("/api/learning/placement", json={"answers": []}).status_code == 401
    assert client.get("/api/learning/path").status_code == 401
    assert client.patch("/api/learning/level", json={"nivel": "B1"}).status_code == 401


def test_chat_invalid_lesson_unit_422_no_orphan_session(client):
    _register(client)
    resp = client.post(
        "/api/chat",
        json={"message_en": "Hello", "lesson_unit_id": "XX-U99"},
    )
    assert resp.status_code == 422
    assert client.get("/api/sessions").json() == []


def test_chat_creates_session_title_first_40_chars(client):
    _register(client)
    msg = "x" * 60
    resp = client.post("/api/chat", json={"message_en": msg})
    assert resp.status_code == 200, resp.text
    sessions = client.get("/api/sessions").json()
    assert sessions[0]["titulo"] == msg[:40]


def test_llm_payload_disables_thinking_and_caps_predict(client, mock_llm):
    # Latencia R1: think=false + num_predict cap no payload Ollama;
    # o contrato JSON do tutor continua identico (chat 200 abaixo).
    _register(client)
    resp = client.post("/api/chat", json={"message_en": "Hello there"})
    assert resp.status_code == 200, resp.text
    captured = json.loads(_log_text(mock_llm))
    assert captured.get("think") is False
    assert captured.get("options", {}).get("num_predict") == tutor.LLM_NUM_PREDICT
    assert tutor.LLM_TIMEOUT_SECONDS == 60


def test_prompt_contains_due_srs_word_and_instruction(client, mock_llm):
    ana = _register(client)
    # Palavra SRS vencida unica e reconhecivel no prompt capturado.
    db.upsert_vocab(ana["id"], "lighthouse", "farol", "The lighthouse is tall.")
    resp = client.post(
        "/api/chat",
        json={"message_en": "Tell me about the sea", "lesson_unit_id": "A1-U1"},
    )
    assert resp.status_code == 200, resp.text
    captured = _log_text(mock_llm)
    assert "lighthouse" in captured.lower()
    assert "use 2-3" in captured.lower()  # instrucao de usar 2-3 vencidas
    # Nivel + unidade atual tambem vao no prompt.
    unit = next(u for u in CURRICULUM["units"]["A1"] if u["id"] == "A1-U1")
    assert unit["titulo"] in captured
    assert "a1" in captured.lower()


def test_chat_sse_tokens_and_done_payload_matches_json(client):
    _register(client)
    # Caminho JSON primeiro (sessao propria).
    r_json = client.post(
        "/api/chat", json={"message_en": "I go yesterday to school"}
    )
    assert r_json.status_code == 200, r_json.text
    j = r_json.json()
    assert r_json.headers.get("content-type", "").startswith("application/json")

    # Caminho SSE: mesmo payload final (ids de msg sao os do caminho SSE).
    with client.stream(
        "POST",
        "/api/chat",
        json={"message_en": "I go yesterday to school"},
        headers={"Accept": "text/event-stream"},
    ) as resp:
        assert resp.status_code == 200
        assert "text/event-stream" in resp.headers.get("content-type", "")
        text = "".join(resp.iter_text())
    assert "event: token" in text
    tokens = []
    done_payload = None
    event = None
    for line in text.splitlines():
        if line.startswith("event: "):
            event = line.split(": ", 1)[1].strip()
        elif line.startswith("data: ") and event:
            data = json.loads(line[len("data: "):])
            if event == "token":
                tokens.append(data["token"])
            elif event == "done":
                done_payload = data
            event = None
    assert done_payload is not None
    # R6: tokens sao do texto PRINCIPAL (reply_pt em aprender), nao do reply_en.
    assert "".join(tokens) == done_payload["main_text"]
    assert done_payload["main_lang"] == "pt"
    assert done_payload["reply_pt"]
    # Payload final identico ao caminho JSON (exceto ids/sessao).
    for key in ("reply_en", "correction", "new_vocab"):
        assert done_payload[key] == j[key], key
    # Mensagens salvas ANTES de streamar: presentes apos o stream.
    msgs = client.get(f"/api/sessions/{done_payload['session_id']}/messages").json()
    assert [m["role"] for m in msgs] == ["user", "assistant"]
    assert msgs[1]["id"] == done_payload["assistant_message_id"]


# ---------------------------------------------------------------- placement


def test_placement_perfect_score_c1_recorded_and_progress(client):
    ana = _register(client)
    resp = client.post("/api/learning/placement", json={"answers": _perfect_answers()})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body == {"nivel": "C1", "score": 8, "meta_dia_min": 15}
    row = db.get_user_learning(ana["id"])
    assert row["nivel"] == "C1"
    assert client.get("/api/progress").json()["nivel"] == "C1"
    path = client.get("/api/learning/path").json()
    assert path["nivel"] == "C1"
    assert len(path["units"]) == 6


def test_placement_zero_score_a1_and_unknown_ids_ignored(client):
    _register(client)
    answers = [{"id": "nao-existe", "value": "is"}] + [
        {"id": t["id"], "value": "errado"} for t in CURRICULUM["placement"]
    ]
    resp = client.post("/api/learning/placement", json={"answers": answers})
    assert resp.status_code == 200, resp.text
    assert resp.json()["score"] == 0
    assert resp.json()["nivel"] == "A1"


def test_placement_incomplete_400_missing_and_no_level_saved(client):
    ana = _register(client)
    # So as 6 choice defaults do bug antigo (4 certas) + written vazias.
    answers = [
        {"id": t["id"], "value": t["answer"]}
        for t in CURRICULUM["placement"]
        if t["kind"] == "choice"
    ] + [
        {"id": "p7", "value": "   "},
        {"id": "p8", "value": ""},
    ]
    resp = client.post("/api/learning/placement", json={"answers": answers})
    assert resp.status_code == 400, resp.text
    body = resp.json()
    assert body["missing"] == [6, 7]
    assert body["detail"]
    # Nada salvo: nivel continua null no perfil/progresso.
    assert client.get("/api/learning/profile").json()["nivel"] is None
    assert client.get("/api/progress").json()["nivel"] is None
    assert tutor.placement_missing_indexes([]) == list(range(8))
    assert tutor.placement_missing_indexes(_perfect_answers()) == []


def test_placement_complete_sets_source_placement(client):
    ana = _register(client)
    resp = client.post("/api/learning/placement", json={"answers": _perfect_answers()})
    assert resp.status_code == 200, resp.text
    perfil = client.get("/api/learning/profile").json()
    assert perfil["nivel"] == "C1"
    assert perfil["level_source"] == "placement"
    assert perfil["placement_taken"] is True
    row = db.get_user_learning(ana["id"])
    assert row["level_source"] == "placement" and row["placement_taken_at"]


def test_warmup_posts_generate_and_never_raises(client, mock_llm, monkeypatch):
    # R2 (f): warmup manda /api/generate com keep_alive e nunca levanta.
    from app import main

    monkeypatch.setenv("LLM_MODEL", "mock-model")
    assert main.warmup_llm_once(timeout=5) is True
    captured = json.loads(_log_text(mock_llm))
    assert captured["model"] == "mock-model"
    assert captured["prompt"] == "hi"
    assert captured["keep_alive"] == "30m"
    monkeypatch.setenv("LLM_BASE_URL", "http://127.0.0.1:1")
    assert main.warmup_llm_once(timeout=2) is False  # LLM down: so loga


def test_placement_bands_and_written_scoring_unit():
    # Bandas documentadas: A1 0-1, A2 2-3, B1 4-5, B2 6, C1 7-8.
    expected = {0: "A1", 1: "A1", 2: "A2", 3: "A2", 4: "B1", 5: "B1", 6: "B2", 7: "C1", 8: "C1"}
    for score, nivel in expected.items():
        assert tutor.nivel_for_score(score) == nivel
    # written p7: keywords [yesterday, went, was]; >=metade = >=2 hits.
    ok = [{"id": "p7", "value": "Yesterday I was happy and went home."}]
    assert tutor.score_placement(ok) == 1
    miss = [{"id": "p7", "value": "Yesterday I played soccer."}]  # 1/3 hits < metade
    assert tutor.score_placement(miss) == 0


def test_patch_level_changes_and_invalid_422(client):
    ana = _register(client)
    client.post("/api/learning/placement", json={"answers": _perfect_answers()})
    resp = client.patch(
        "/api/learning/level", json={"nivel": "B1", "meta_dia_min": 30}
    )
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"nivel": "B1", "meta_dia_min": 30}
    assert client.get("/api/progress").json()["nivel"] == "B1"
    row = db.get_user_learning(ana["id"])
    assert (row["nivel"], int(row["meta_dia_min"])) == ("B1", 30)
    # Sem meta no PATCH: preserva a meta existente.
    resp2 = client.patch("/api/learning/level", json={"nivel": "A2"})
    assert resp2.json() == {"nivel": "A2", "meta_dia_min": 30}
    for bad in ("X9", "a1", "", "D1"):
        assert (
            client.patch("/api/learning/level", json={"nivel": bad}).status_code == 422
        ), bad


# --------------------------------------------------------------------- path


def test_path_a1_default_8_units_sequential_status(client):
    ana = _register(client)
    # Sem placement: default documentado A1.
    db.record_attempt(ana["id"], "A1-U1", 5, 5)  # concluida
    db.record_attempt(ana["id"], "A1-U2", 2, 5)  # tentativa incompleta
    path = client.get("/api/learning/path").json()
    assert path["nivel"] == "A1"
    assert len(path["units"]) == 9
    status = {u["id"]: u["status"] for u in path["units"]}
    assert status["A1-U1"] == "concluida"
    assert status["A1-U2"] == "em_andamento"
    assert status["A1-U3"] == "bloqueada"
    assert status["A1-U8"] == "bloqueada"
    for u in path["units"]:
        assert set(u) == {"id", "titulo", "can_do", "status"}
        assert u["titulo"] and u["can_do"]


def test_path_all_concluded_no_em_andamento(client):
    ana = _register(client)
    client.patch("/api/learning/level", json={"nivel": "B1"})
    for u in CURRICULUM["units"]["B1"]:
        db.record_attempt(ana["id"], u["id"], 8, 8)
    path = client.get("/api/learning/path").json()
    assert len(path["units"]) == 6
    assert all(u["status"] == "concluida" for u in path["units"])


def test_later_attempt_overrides_earlier_status(client):
    ana = _register(client)
    db.record_attempt(ana["id"], "A1-U1", 5, 5)
    db.record_attempt(ana["id"], "A1-U1", 1, 5)  # ultima attempt manda
    path = client.get("/api/learning/path").json()
    status = {u["id"]: u["status"] for u in path["units"]}
    assert status["A1-U1"] == "em_andamento"
    assert status["A1-U2"] == "bloqueada"


# --------------------------------------------------------------- isolamento


def test_user_b_path_own_and_chat_other_session_404(client):
    ana = _register(client)
    client.post("/api/learning/placement", json={"answers": _perfect_answers()})
    r = client.post("/api/chat", json={"message_en": "I go yesterday to school"})
    assert r.status_code == 200, r.text
    session_a = r.json()["session_id"]

    bia = _switch_to_b(client)
    # B nao ve o nivel do A: sem placement dele, path e o default A1 dele.
    path_b = client.get("/api/learning/path").json()
    assert path_b["nivel"] == "A1"
    assert [u["id"] for u in path_b["units"]] == [
        u["id"] for u in CURRICULUM["units"]["A1"]
    ]
    assert client.get("/api/progress").json()["nivel"] is None
    # Chat na sessao do A = 404 (anti-enumeracao), nao 403.
    resp = client.post(
        "/api/chat", json={"session_id": session_a, "message_en": "Hello"}
    )
    assert resp.status_code == 404
    # E as mensagens da sessao do A tambem sao 404 p/ B.
    assert client.get(f"/api/sessions/{session_a}/messages").status_code == 404
    # B consegue conversar na propria sessao nova.
    own = client.post("/api/chat", json={"message_en": "Hello, I am Bia"})
    assert own.status_code == 200
    assert own.json()["session_id"] != session_a
    assert client.get(f"/api/sessions/{own.json()['session_id']}/messages").json()


def test_curriculum_structure_counts():
    units = CURRICULUM["units"]
    assert len(CURRICULUM["placement"]) == 8
    for lvl, n_units, n_vocab in (("A1", 9, 12), ("A2", 8, 12)):
        assert len(units[lvl]) == n_units
        for u in units[lvl]:
            assert len(u["vocabulario"]) == (4 if u["id"] == "A1-U9" else n_vocab)
            assert u["topicos_conversa"] and u["frases_modelo"]
    for lvl in ("B1", "B2", "C1"):
        assert len(units[lvl]) >= 6
        for u in units[lvl]:
            assert len(u["vocabulario"]) >= 8
    ids = [u["id"] for lvl in units.values() for u in lvl]
    assert len(ids) == len(set(ids))


def test_correcao_que_so_troca_numero_por_palavra_e_descartada():
    # "6" e "six" sao a MESMA fala: nao existe correcao a fazer.
    assert tutor._correction_tolerante({
        "original": "I wake up at 6.",
        "corrected": "I wake up at six.",
        "explanation_pt": "O número deveria ser escrito por extenso.",
    }) is None
    # Um numero diferente e correcao de verdade: continua passando.
    assert tutor._correction_tolerante({
        "original": "I wake up at 6.",
        "corrected": "I wake up at 7.",
        "explanation_pt": "O número está diferente.",
    }) is not None


def test_o_llm_recebe_o_alvo_quando_a_unica_diferenca_e_o_numero():
    fonte = Path(tutor.__file__).read_text(encoding="utf-8")
    corpo = fonte[fonte.index("def _build_chat_messages"):]
    corpo = corpo[:corpo.index("\ndef ", 1)]
    assert "mesma_fala_normalizada(message_en, alvo_drill)" in corpo
    assert "conteudo_aluno = alvo_drill" in corpo
    # A mensagem original do aluno nao e sobrescrita, so a copia enviada.
    assert "conteudo_aluno = message_en" in corpo
