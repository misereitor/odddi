"""A API de ATTEMPTS v2, o derive de unidade e o vinculo de sessao (todo 8).

Provas (os aceites do briefing do todo 8):

- (1) item `verificada` de A1-U1 com resposta CORRETA -> 200,
  `evidence_state='verificada'`, `score=1.0`, `acertos=1`, `total=1`;
- (2) resposta ERRADA -> 200, `score=0.0`, `acertos=0` e o ERRO CONTA
  no denominador da bateria (`total` sobe) + o erro de item CURRICULAR
  nao altera a retencao SRS;
- (2b) `kind`/`evidence_state` divergentes do cliente -> o servidor
  IGNORA e a divergencia fica no `details_json`;
- (2c) `response` vazia em item `verificada` -> 422 e nada gravado;
- (2d)/(2d2)/(2d2b) o contrato da prova de STT;
- (2d2c) o replay EXATO depois do `finish` -> 200 e sem linha nova;
- (2d2d) a MESMA `submission_id` com `session_id` DIFERENTE -> 409
  `submission_id_conflitante`;
- (2d3) sessao encerrada -> 409 e `attempts` sem linha nova;
- (2e) o item cujo `unit_id` derivado nao bate com o atribuido -> 422;
- (2e2) o ciclo do REPARO (erro -> item continua ativo -> reparar) com o
  degrau do ladder, a bateria e a retencao intactas;
- (3) a MESMA `submission_id` -> 200 e `attempts` com 1 linha;
- (4) `session_id` alheio -> 404 e nada gravado;
- (5)/(6) `unit_id`/`step_id` incompativeis -> 422;
- (7) o item de outra unidade que ESTAVA atribuido -> 200 e a evidencia
  gravada contra a unidade DELE;
- (8) a rota LEGADA (`POST /api/learning/attempts`) continua, com
  `kind='manual_close'` + `evidence_state='desconhecida'`, e
  `GET /api/learning/path` continua com `A1-U1 == "concluida"`;
- (9) `GET /api/learning/units/A1-U1` -> `status` e o estado por passo;
- (10) `acertos`/`total` do cliente sao IGNORADOS;
- (11) o CICLO PUBLICO do dominio (sem INSERT direto em `attempts`);
- (12) o contrato do STT (4 resultados distintos, via HTTP).

DB temporario por teste (`tmp_path` + `DB_PATH`) e NENHUMA chamada ao
Ollama real.
"""

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
from fastapi.testclient import TestClient

from app import curriculum, db, scoring
from app.main import app

T0 = datetime(2026, 12, 12, 12, 0, 0, tzinfo=timezone.utc)
DIA = timedelta(days=1)
HORA = timedelta(hours=1)


def _iso(momento: datetime) -> str:
    return momento.isoformat()


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def db_file(tmp_path, monkeypatch):
    path = tmp_path / "test.db"
    monkeypatch.setenv("DB_PATH", str(path))
    monkeypatch.setenv("ALLOW_REGISTRATION", "1")
    monkeypatch.setenv("LLM_WARMUP", "0")
    db.init_db()
    yield path


@pytest.fixture()
def mock_llm(tmp_path, monkeypatch):
    """O LLM mock LOCAL (nenhum Ollama real dentro do teste)."""
    import importlib.util

    mock_path = Path(__file__).resolve().parent / "mock_llm_server.py"
    spec = importlib.util.spec_from_file_location("mock_llm_server", mock_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    log_path = tmp_path / "mock_llm_last_request.json"
    server, base_url = module.start_mock_llm(mode="valid", log_path=str(log_path))
    monkeypatch.setenv("LLM_BASE_URL", base_url)
    monkeypatch.setenv("TUTOR_MODEL", "mock-model")
    monkeypatch.setenv("MOCK_LLM_LOG", str(log_path))
    yield server
    server.shutdown()
    server.server_close()


@pytest.fixture()
def client(db_file, monkeypatch):
    """O cliente COM o relogio do servidor CONGELADO em `T0`."""
    import app.learning as learn

    monkeypatch.setattr(learn, "_relogio_do_servidor", lambda: T0)
    with TestClient(app) as c:
        yield c


def _registrar(client, email="ana@example.com", nome="Ana"):
    resp = client.post(
        "/api/auth/register",
        json={"nome": nome, "email": email, "senha": "senha-forte-1"},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def _perfil(user_id, nivel="A1"):
    conn = db.get_connection()
    try:
        with conn:
            conn.execute(
                "INSERT INTO user_learning (user_id, nivel, criado_em,"
                " atualizado_em, level_source, placement_taken_at)"
                " VALUES (?, ?, ?, ?, 'placement', ?)",
                (
                    int(user_id),
                    nivel,
                    _iso(T0),
                    _iso(T0),
                    _iso(T0),
                ),
            )
    finally:
        conn.close()


def _goal(user_id, goal="viagem"):
    conn = db.get_connection()
    try:
        with conn:
            conn.execute("INSERT INTO user_prefs (user_id, goal) VALUES (?, ?)", (int(user_id), goal))
    finally:
        conn.close()


def _aluno(client, email="ana@example.com", nome="Ana", nivel="A1", goal="viagem"):
    user = _registrar(client, email=email, nome=nome)
    _perfil(user["id"], nivel=nivel)
    _goal(user["id"], goal=goal)
    return user


def _n_linhas(tabela, user_id=None):
    conn = db.get_connection()
    try:
        if user_id is None:
            linha = conn.execute(f"SELECT COUNT(*) AS n FROM {tabela}").fetchone()
        else:
            linha = conn.execute(
                f"SELECT COUNT(*) AS n FROM {tabela} WHERE user_id = ?", (int(user_id),)
            ).fetchone()
        return int(linha["n"])
    finally:
        conn.close()


def _tentativas(user_id):
    conn = db.get_connection()
    try:
        return [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM attempts WHERE user_id = ? ORDER BY id ASC", (int(user_id),)
            ).fetchall()
        ]
    finally:
        conn.close()


def _sessao(user_id, session_id):
    conn = db.get_connection()
    try:
        linha = conn.execute(
            "SELECT id, user_id, status, unit_id, step_id, assignment_json,"
            " plan_date, plan_id FROM learning_sessions WHERE id = ? AND user_id = ?",
            (int(session_id), int(user_id)),
        ).fetchone()
        return dict(linha) if linha is not None else None
    finally:
        conn.close()


def _sessoes(user_id):
    conn = db.get_connection()
    try:
        return [
            dict(r)
            for r in conn.execute(
                "SELECT id, status, plan_date, plan_id, unit_id, step_id,"
                " assignment_json FROM learning_sessions WHERE user_id = ?"
                " ORDER BY id ASC",
                (int(user_id),),
            ).fetchall()
        ]
    finally:
        conn.close()


def _abrir_plano(client, user, unit_id=None):
    """Abre a sessao de plano do dia e devolve `(session_id, itens)`."""
    url = "/api/learning/plan/today"
    if unit_id:
        url += f"?unit_id={unit_id}"
    plano = client.get(url).json()
    resp = client.post("/api/learning/plan/start", json={"plan_id": plano["plan_id"]})
    assert resp.status_code == 200, resp.text
    corpo = resp.json()
    return int(corpo["session_id"]), corpo["itens"], corpo


def _sessao_de_plano_de_outro_dia(client, user, dias=1):
    """A sessao de PLANO de OUTRO dia (o `plan/start` e idempotente no
    mesmo dia: so o relógio avancado abre outra sessao)."""
    import app.learning as learn

    T1 = T0 + timedelta(days=dias)
    original = learn._relogio_do_servidor
    try:
        learn._relogio_do_servidor = lambda: T1
        session_id, itens, _ = _abrir_plano(client, user)
    finally:
        learn._relogio_do_servidor = original
    return session_id


def _avancar_ate(client, session_id, itens, alvo):
    """Responde os itens ANTERIORES ao `alvo` (o cursor e uma posicao)."""
    indice = itens.index(alvo)
    for item in itens[:indice]:
        resp = _submeter(
            client,
            session_id,
            item,
            _chave_de(str(item["item_id"])),
            submission_id=f"avanca-{item['item_id']}",
        )
        assert resp.status_code == 200, resp.text


def _item_ativo(client):
    corpo = client.get("/api/learning/plan/current").json()
    return corpo["item_ativo"]


def _chave_de(item_id, resposta=None):
    """A resposta CERTA de um item fechado (a chave curada)."""
    item = curriculum.get_item(item_id)
    assert item is not None, item_id
    if item["item_type"] == "multiple_choice":
        return str(item["answer_key"])
    if item["item_type"] == "keyword_set":
        return " ".join(str(k) for k in item["keywords"])
    return str(item["answer_key"])


def _submeter(client, session_id, item, resposta, *, submission_id="sub-1",
              action="texto", stt_proof_id=None, repair=False, **extra):
    corpo = {
        "session_id": int(session_id),
        "occurrence_id": item["occurrence_id"],
        "item_id": str(item["item_id"]),
        "response": resposta,
        "submission_id": submission_id,
        "action": action,
    }
    if stt_proof_id:
        corpo["stt_proof_id"] = stt_proof_id
    if repair:
        corpo["repair"] = True
    corpo.update(extra)
    return client.post("/api/learning/attempts/v2", json=corpo)


# ---------------------------------------------------------------------------
# (1) A resposta CORRETA de um item fechado
# ---------------------------------------------------------------------------


def test_resposta_correta_grava_verificada_com_score_1(client):
    """(1) 200, `verificada`, `score=1.0`, `acertos=1`, `total=1`."""
    user = _aluno(client)
    session_id, itens, _ = _abrir_plano(client, user)
    ativo = itens[0]
    item_id = str(ativo["item_id"])
    resp = _submeter(
        client, session_id, ativo, _chave_de(item_id), submission_id="sub-correta"
    )
    assert resp.status_code == 200, resp.text
    corpo = resp.json()
    assert corpo["evidence_state"] == "verificada"
    assert corpo["score"] == 1.0
    assert corpo["acertos"] == 1
    assert corpo["total"] == 1
    assert corpo["unit_id"] == ativo["unit_id"]
    assert corpo["step_id"] == ativo["step_id"]
    # A `answer_key` SAI depois da avaliacao (so para item fechado).
    assert corpo["answer_key"]
    # A linha gravada carrega a sessao, a ocorrencia e o item (colunas).
    linhas = _tentativas(user["id"])
    assert len(linhas) == 1
    linha = linhas[0]
    assert linha["session_id"] == session_id
    assert linha["occurrence_id"] == ativo["occurrence_id"]
    assert linha["item_id"] == item_id
    assert linha["evidence_state"] == "verificada"
    assert linha["kind"] == "closed_item"
    assert linha["submission_id"] == "sub-correta"


def test_cursor_avanca_um_item_e_grava_o_passo_ativo(client):
    """O item CERTO avanca o cursor EXATAMENTE 1 posicao."""
    user = _aluno(client)
    session_id, itens, _ = _abrir_plano(client, user)
    ativo = itens[0]
    resp = _submeter(
        client, session_id, ativo, _chave_de(str(ativo["item_id"])), submission_id="sub-1"
    )
    assert resp.status_code == 200, resp.text
    depois = _item_ativo(client)
    assert depois["occurrence_id"] != ativo["occurrence_id"]
    sessao = _sessao(user["id"], session_id)
    assert sessao["step_id"] == ativo["step_id"]


# ---------------------------------------------------------------------------
# (2) A resposta ERRADA: conta no denominador e NAO avanca o cursor
# ---------------------------------------------------------------------------


def test_resposta_wrong_grava_verificada_com_score_0_e_nao_avanca(client):
    """(2) 200, `score=0.0`, `acertos=0`, `total=1` (o erro conta no
    denominador da bateria) e o cursor NAO avanca."""
    user = _aluno(client)
    session_id, itens, _ = _abrir_plano(client, user)
    ativo = itens[0]
    resp = _submeter(
        client, session_id, ativo, "resposta-errada-xyz", submission_id="sub-errada"
    )
    assert resp.status_code == 200, resp.text
    corpo = resp.json()
    assert corpo["evidence_state"] == "verificada"
    assert corpo["score"] == 0.0
    assert corpo["acertos"] == 0
    assert corpo["total"] == 1  # o ERRO conta no denominador da bateria
    # O cursor NAO avanca (g0d): a ocorrencia continua ativa.
    depois = _item_ativo(client)
    assert depois["occurrence_id"] == ativo["occurrence_id"]
    assert depois["repair_state"] == "pendente"


def test_erro_de_item_curricular_nao_altera_a_retencao_srs(client):
    """(2) O erro de item CURRICULAR nao muda a retencao SRS (numerador,
    denominador e `rate` identicos — regra 10)."""
    user = _aluno(client)
    antes = scoring.retention_7d(user["id"], now=T0)
    session_id, itens, _ = _abrir_plano(client, user)
    ativo = itens[0]
    resp = _submeter(
        client, session_id, ativo, "resposta-errada-xyz", submission_id="sub-errada"
    )
    assert resp.status_code == 200, resp.text
    depois = scoring.retention_7d(user["id"], now=T0)
    assert depois["n"] == antes["n"]
    assert depois["answered"] == antes["answered"]
    assert depois["rate"] == antes["rate"]


def test_divergencia_do_cliente_e_ignorada_e_registrada(client):
    """(2b) `kind`/`evidence_state` divergentes -> o servidor IGNORA e a
    divergencia fica no `details_json` (nao e 422)."""
    user = _aluno(client)
    session_id, itens, _ = _abrir_plano(client, user)
    ativo = itens[0]
    resp = _submeter(
        client,
        session_id,
        ativo,
        _chave_de(str(ativo["item_id"])),
        submission_id="sub-divergente",
        kind="free_production",
        evidence_state="praticada",
        acertos=5,
        total=5,
    )
    assert resp.status_code == 200, resp.text
    corpo = resp.json()
    assert corpo["evidence_state"] == "verificada"
    linhas = _tentativas(user["id"])
    assert len(linhas) == 1
    detalhes = json.loads(linhas[0]["details_json"])
    assert detalhes["kind"] == "closed_item"
    assert detalhes["evidence_state"] == "verificada"
    assert "divergencia_cliente" in detalhes
    assert detalhes["divergencia_cliente"]["kind"] == "free_production"
    assert detalhes["divergencia_cliente"]["acertos"] == 5
    # O `details_json` NUNCA carrega o gabarito nem a transcricao.
    serial = json.dumps(detalhes, ensure_ascii=False)
    assert "answer_key" not in serial
    assert _chave_de(str(ativo["item_id"])) not in serial


def test_details_json_nunca_carrega_o_gabarito(client):
    """O `details_json` guarda os DIGESTS e os marcadores — nunca o
    gabarito nem a transcricao (regra 19)."""
    user = _aluno(client)
    session_id, itens, _ = _abrir_plano(client, user)
    # Um item `keyword_set` (o `detail` do score traz
    # `keywords_found`/`keywords_missing` — o gabarito).
    alvo = None
    for item in itens:
        if str(item.get("item_id") or "").endswith("-s2-i1"):
            alvo = item
            break
    assert alvo is not None, itens
    # O item `s1-i1` so fica ATIVO depois dos itens da frente.
    _avancar_ate(client, session_id, itens, alvo)
    resp = _submeter(
        client, session_id, alvo, _chave_de(str(alvo["item_id"])), submission_id="s1"
    )
    assert resp.status_code == 200, resp.text
    detalhes = json.loads(_tentativas(user["id"])[-1]["details_json"])
    assert "keywords_found" not in detalhes
    assert "keywords_missing" not in detalhes
    assert "answer_key" not in detalhes
    assert "expected_word" not in detalhes
    # Os digests e os marcadores ESTAO la.
    assert detalhes["digest_bruto"]
    assert detalhes["digest_canonico"]
    assert detalhes["evidence_state"] == "verificada"


def test_resposta_vazia_em_item_verificada_422_e_nada_gravado(client):
    """(2c) `response` vazia -> 422 e NADA gravado."""
    user = _aluno(client)
    session_id, itens, _ = _abrir_plano(client, user)
    ativo = itens[0]
    resp = _submeter(client, session_id, ativo, "   ", submission_id="sub-vazia")
    assert resp.status_code == 422, resp.text
    assert _tentativas(user["id"]) == []


def test_acertos_e_total_do_cliente_sao_ignorados(client):
    """(10) O score vem do servidor: `acertos`/`total` do cliente sao
    IGNORADOS."""
    user = _aluno(client)
    session_id, itens, _ = _abrir_plano(client, user)
    ativo = itens[0]
    resp = _submeter(
        client,
        session_id,
        ativo,
        _chave_de(str(ativo["item_id"])),
        submission_id="sub-score",
        acertos=0,
        total=99,
    )
    assert resp.status_code == 200, resp.text
    corpo = resp.json()
    assert corpo["acertos"] == 1
    assert corpo["total"] == 1


# ---------------------------------------------------------------------------
# (3)/(2d2c)/(2d2d) A idempotencia por `submission_id`
# ---------------------------------------------------------------------------


def test_mesma_submission_id_devolve_200_e_uma_linha(client):
    """(3) Reenviar a MESMA `submission_id` -> 200 e `attempts` com 1
    linha."""
    user = _aluno(client)
    session_id, itens, _ = _abrir_plano(client, user)
    ativo = itens[0]
    resp = _chave_de(str(ativo["item_id"]))
    primeiro = _submeter(client, session_id, ativo, resp, submission_id="sub-x")
    assert primeiro.status_code == 200, primeiro.text
    segundo = _submeter(client, session_id, ativo, resp, submission_id="sub-x")
    assert segundo.status_code == 200, segundo.text
    assert len(_tentativas(user["id"])) == 1


def test_mesma_submission_id_com_session_id_different_409(client):
    """(2d2d) A MESMA `submission_id` com `session_id` DIFERENTE -> 409
    `submission_id_conflitante` e nada gravado."""
    user = _aluno(client)
    session_id, itens, _ = _abrir_plano(client, user)
    ativo = itens[0]
    resp = _chave_de(str(ativo["item_id"]))
    assert _submeter(client, session_id, ativo, resp, submission_id="sub-y").status_code == 200
    # A MESMA `submission_id` com outro `session_id` (outra sessao).
    outra, itens2, _ = _abrir_plano(client, user)
    conflito = _submeter(client, outra, itens2[0], resp, submission_id="sub-y")
    assert conflito.status_code == 409, conflito.text
    assert conflito.json()["detail"]["reason"] == "submission_id_conflitante"
    assert len(_tentativas(user["id"])) == 1


def test_replay_exato_apos_o_finish_200_e_sem_linha_nova(client):
    """(2d2c) O replay EXATO depois do `plan/finish` -> 200 idempotente e
    NENHUMA linha nova (o replay vem ANTES da guarda de sessao
    encerrada)."""
    user = _aluno(client)
    session_id, itens, _ = _abrir_plano(client, user)
    ativo = itens[0]
    resp = _chave_de(str(ativo["item_id"]))
    assert _submeter(client, session_id, ativo, resp, submission_id="sub-z").status_code == 200
    finish = client.post("/api/learning/plan/finish", json={"session_id": session_id})
    assert finish.status_code == 200, finish.text
    replay = _submeter(client, session_id, ativo, resp, submission_id="sub-z")
    assert replay.status_code == 200, replay.text
    assert len(_tentativas(user["id"])) == 1


# ---------------------------------------------------------------------------
# (4) A sessao alheia
# ---------------------------------------------------------------------------


def test_session_id_foreign_404_e_nada_gravado(client):
    """(4) A `session_id` de OUTRO usuario -> 404 e nada gravado."""
    ana = _aluno(client, email="ana@example.com")
    # O Bruno tem o SEU proprio cliente (o cookie e dele).
    with TestClient(app) as outro:
        bruno = _aluno(outro, email="bruno@example.com", nome="Bruno")
        session_id, itens, _ = _abrir_plano(outro, bruno)
        ativo = itens[0]
    resp = client.post(
        "/api/learning/attempts/v2",
        json={
            "session_id": int(session_id),
            "occurrence_id": ativo["occurrence_id"],
            "item_id": str(ativo["item_id"]),
            "response": _chave_de(str(ativo["item_id"])),
            "submission_id": "sub-alheia",
            "action": "texto",
        },
    )
    assert resp.status_code == 404, resp.text
    assert _tentativas(ana["id"]) == []
    assert _tentativas(bruno["id"]) == []


# ---------------------------------------------------------------------------
# (5)/(6)/(7) A DERIVACAO da unidade e do passo
# ---------------------------------------------------------------------------


def test_item_inexistente_no_curriculo_422(client):
    """(5) Um `item_id` que nao existe no curriculo -> 422 e nada
    gravado."""
    user = _aluno(client)
    session_id, itens, _ = _abrir_plano(client, user)
    ativo = dict(itens[0])
    ativo["item_id"] = "A1-U1-s1-i99"
    resp = _submeter(client, session_id, ativo, "qualquer", submission_id="sub-item")
    assert resp.status_code == 422, resp.text
    assert _tentativas(user["id"]) == []


def test_item_de_outra_unidade_que_nao_foi_atribuido_422(client):
    """(2e)/(D6) O `item_id` de OUTRA unidade que NAO esta atribuida no
    plano do dia -> **422 `item_nao_atribuido`** (a checagem (iii) do
    briefing vem ANTES da (iii-bis): e o `assignment_json` que diz o que
    esta atribuido).

    A ordem normativa do briefing e (iii) 422 `item_nao_atribuido`
    ("o `unit_id`/`step_id` derivado do item deve bater com o item
    atribuido no plano do dia") e, depois, (iii-bis) 409 `item_nao_ativo`
    ("o `item_id` do cliente != o `item_id` da ocorrencia ativa").
    """
    user = _aluno(client)
    session_id, itens, _ = _abrir_plano(client, user)
    ativo = dict(itens[0])
    ativo["item_id"] = "A2-U5-s1-i1"
    resp = _submeter(client, session_id, ativo, "qualquer", submission_id="sub-outra")
    assert resp.status_code == 422, resp.text
    assert resp.json()["detail"]["reason"] == "item_nao_atribuido"
    assert _tentativas(user["id"]) == []
    # A sessao NAO troca de unidade.
    sessao = _sessao(user["id"], session_id)
    assert sessao["unit_id"] == itens[0]["unit_id"]


def test_item_de_outra_unidade_na_occurrence_ativa_409(client):
    """(g0c)(i-bis) O `item_id` de OUTRA unidade que ESTA atribuida no
    plano, mas na `occurrence` ATIVA -> **409 `item_nao_ativo`** (a
    occurrence e a autoridade sobre o que e o item ativo)."""
    user = _aluno(client)
    session_id, itens, _ = _abrir_plano(client, user)
    # Um item de outra unidade ATRIBUIDO no plano (o `A1-U2-s1-i1`).
    conn = db.get_connection()
    try:
        with conn:
            linha = conn.execute(
                "SELECT assignment_json FROM learning_sessions WHERE id = ?",
                (int(session_id),),
            ).fetchone()
            assignment = json.loads(linha["assignment_json"])
            assignment["itens"].append(
                {
                    "kind": "new",
                    "item_id": "A1-U2-s1-i1",
                    "opportunity_id": None,
                    "unit_id": "A1-U2",
                    "step_id": "A1-U2-s1",
                    "estimated_min": 0,
                    "item_kind": "verificada",
                    "variante": "normal",
                    "apoio": False,
                    "occurrence_id": "occ-outra",
                }
            )
            conn.execute(
                "UPDATE learning_sessions SET assignment_json = ? WHERE id = ?",
                (json.dumps(assignment, ensure_ascii=False, sort_keys=True), int(session_id)),
            )
    finally:
        conn.close()
    # O request manda a `occurrence_id` do item ATIVO (o `A1-U1-s2-i1`)
    # com o `item_id` de OUTRA unidade -> 409 `item_nao_ativo`.
    ativo = dict(itens[0])
    ativo["item_id"] = "A1-U2-s1-i1"
    resp = _submeter(client, session_id, ativo, "qualquer", submission_id="sub-outra")
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"]["reason"] == "item_nao_ativo"
    assert _tentativas(user["id"]) == []


def test_step_id_mismatch_com_a_unidade_422(client):
    """(6) O `step_id` que nao pertence a `unit_id` do item -> 422 (a
    evidencia e sempre contra a unidade do ITEM)."""
    user = _aluno(client)
    session_id, itens, _ = _abrir_plano(client, user)
    # O item `A1-U2-s1-i1` com o `step_id` de outra unidade no
    # `assignment_json` (a corrupcao que a checagem (iii) pega).
    conn = db.get_connection()
    try:
        with conn:
            linha = conn.execute(
                "SELECT assignment_json FROM learning_sessions WHERE id = ?",
                (int(session_id),),
            ).fetchone()
            assignment = json.loads(linha["assignment_json"])
            assignment["itens"][0]["item_id"] = "A1-U2-s1-i1"
            assignment["itens"][0]["unit_id"] = "A1-U1"
            assignment["itens"][0]["step_id"] = "A1-U1-s1"
            conn.execute(
                "UPDATE learning_sessions SET assignment_json = ? WHERE id = ?",
                (json.dumps(assignment, ensure_ascii=False, sort_keys=True), int(session_id)),
            )
    finally:
        conn.close()
    ativo = {
        "occurrence_id": assignment["itens"][0]["occurrence_id"],
        "item_id": "A1-U2-s1-i1",
    }
    resp = _submeter(client, session_id, ativo, "qualquer", submission_id="sub-step")
    assert resp.status_code == 422, resp.text
    assert _tentativas(user["id"]) == []


def test_item_de_outra_unidade_atribuido_e_aceito(client):
    """(7) Um item de OUTRA unidade que ESTAVA atribuido no plano e
    aceito (200) e a evidencia e gravada contra a unidade DELE."""
    user = _aluno(client)
    session_id, itens, _ = _abrir_plano(client, user)
    # A sessao do dia pode ter itens de unidades diferentes; o teste
    # monta um plano com dois itens de unidades diferentes.
    from app import db as _db

    conn = _db.get_connection()
    try:
        with conn:
            linha = conn.execute(
                "SELECT assignment_json FROM learning_sessions WHERE id = ?",
                (int(session_id),),
            ).fetchone()
            assignment = json.loads(linha["assignment_json"])
            itens = assignment["itens"]
            itens.append(
                {
                    "kind": "new",
                    "item_id": "A1-U2-s1-i1",
                    "opportunity_id": None,
                    "unit_id": "A1-U2",
                    "step_id": "A1-U2-s1",
                    "estimated_min": 0,
                    "item_kind": "verificada",
                    "variante": "normal",
                    "apoio": False,
                    "occurrence_id": "occ-outra-unidade",
                }
            )
            assignment["itens"] = itens
            assignment["cursor"] = len(itens) - 1
            conn.execute(
                "UPDATE learning_sessions SET assignment_json = ? WHERE id = ?",
                (json.dumps(assignment, ensure_ascii=False, sort_keys=True), int(session_id)),
            )
    finally:
        conn.close()
    ativo = {"occurrence_id": "occ-outra-unidade", "item_id": "A1-U2-s1-i1"}
    resp = _submeter(
        client, session_id, ativo, _chave_de("A1-U2-s1-i1"), submission_id="sub-outra-ok"
    )
    assert resp.status_code == 200, resp.text
    corpo = resp.json()
    assert corpo["unit_id"] == "A1-U2"
    assert corpo["step_id"] == "A1-U2-s1"
    linhas = _tentativas(user["id"])
    assert len(linhas) == 1
    assert linhas[0]["unit_id"] == "A1-U2"


# ---------------------------------------------------------------------------
# (2d3) A sessao encerrada
# ---------------------------------------------------------------------------


def test_sessao_encerrada_409_e_nada_gravado(client):
    """(2d3) Uma submissao NOVA numa sessao encerrada -> 409 e `attempts`
    sem linha nova."""
    user = _aluno(client)
    session_id, itens, _ = _abrir_plano(client, user)
    ativo = itens[0]
    finish = client.post("/api/learning/plan/finish", json={"session_id": session_id})
    assert finish.status_code == 200, finish.text
    resp = _submeter(
        client, session_id, ativo, _chave_de(str(ativo["item_id"])), submission_id="sub-enc"
    )
    assert resp.status_code == 409, resp.text
    assert _tentativas(user["id"]) == []


# ---------------------------------------------------------------------------
# (g0c) As guardas de POSICAO
# ---------------------------------------------------------------------------


def test_item_futuro_409_item_nao_ativo(client):
    """(g0c)(i) O item FUTURO -> 409 `item_nao_ativo`, nada gravado."""
    user = _aluno(client)
    session_id, itens, _ = _abrir_plano(client, user)
    futuro = itens[1]
    resp = _submeter(
        client, session_id, futuro, _chave_de(str(futuro["item_id"])), submission_id="sub-futuro"
    )
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"]["reason"] == "item_nao_ativo"
    assert _tentativas(user["id"]) == []


def test_item_id_divergente_da_occurrence_ativa_409(client):
    """(g0c)(i-bis) A `occurrence_id` do item ATIVO com o `item_id` de
    OUTRO item -> 409 `item_nao_ativo` (checagem (iii-bis))."""
    user = _aluno(client)
    session_id, itens, _ = _abrir_plano(client, user)
    ativo = itens[0]
    outro = dict(ativo)
    outro["item_id"] = str(itens[1]["item_id"])
    resp = _submeter(
        client, session_id, outro, _chave_de(str(itens[1]["item_id"])), submission_id="sub-iii-bis"
    )
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"]["reason"] == "item_nao_ativo"
    assert _tentativas(user["id"]) == []


def test_submissao_comum_apos_o_erro_409_reparo_pendente(client):
    """(g0c)(i-ter) A submissao COMUM sobre a ocorrencia com evidencia
    ERRADA -> 409 `reparo_pendente` e nada gravado."""
    user = _aluno(client)
    session_id, itens, _ = _abrir_plano(client, user)
    ativo = itens[0]
    assert _submeter(
        client, session_id, ativo, "errado-xyz", submission_id="sub-erro"
    ).status_code == 200
    comum = _submeter(
        client, session_id, ativo, _chave_de(str(ativo["item_id"])), submission_id="sub-comum"
    )
    assert comum.status_code == 409, comum.text
    assert comum.json()["detail"]["reason"] == "reparo_pendente"
    assert len(_tentativas(user["id"])) == 1


# ---------------------------------------------------------------------------
# (2e2) O REPARO
# ---------------------------------------------------------------------------


def test_reparo_valido_zera_o_degrau_e_preserva_a_bateria(client):
    """(2e2)(ii) O reparo VALIDO: 200, evidencia com `repair_of`, cursor
    intacto, bateria NAO recontada e degrau 0."""
    user = _aluno(client)
    session_id, itens, _ = _abrir_plano(client, user)
    ativo = itens[0]
    item_id = str(ativo["item_id"])
    assert _submeter(client, session_id, ativo, "errado-xyz", submission_id="s1").status_code == 200
    antes = _item_ativo(client)
    assert antes["occurrence_id"] == ativo["occurrence_id"]
    retencao_antes = scoring.retention_7d(user["id"], now=T0)
    reparo = _submeter(client, session_id, ativo, _chave_de(item_id), submission_id="s2", repair=True)
    assert reparo.status_code == 200, reparo.text
    corpo = reparo.json()
    assert corpo["evidence_state"] == "verificada"
    assert corpo["score"] == 1.0
    # A retencao SRS fica INALTERADA (numerador, denominador e `rate`).
    retencao_depois = scoring.retention_7d(user["id"], now=T0)
    assert retencao_depois["n"] == retencao_antes["n"]
    assert retencao_depois["answered"] == retencao_antes["answered"]
    assert retencao_depois["rate"] == retencao_antes["rate"]
    # O cursor NAO avanca (o reparo mantem o item ativo).
    assert _item_ativo(client)["occurrence_id"] == ativo["occurrence_id"]
    linhas = _tentativas(user["id"])
    assert len(linhas) == 2
    assert linhas[1]["repair_of"] == linhas[0]["id"]
    assert linhas[1]["occurrence_id"] == ativo["occurrence_id"]
    # A bateria NAO recontou: o denominador continua com UM item (o
    # erro original, que e o que conta).
    from app import level as _level

    conn = db.get_connection()
    try:
        linhas_sessao = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM attempts WHERE session_id = ?", (int(session_id),)
            ).fetchall()
        ]
    finally:
        conn.close()
    bateria = _level._bateria(linhas_sessao)
    assert bateria["itens"] == 1
    # O degrau do ladder zera.
    assert _item_ativo(client)["rung"] == 0
    assert _item_ativo(client)["repair_state"] == "resolvido"


def test_reparo_falho_avanca_o_degrau(client):
    """(2e2)(ii) O reparo FALHO -> o degrau AVANCA 1."""
    user = _aluno(client)
    session_id, itens, _ = _abrir_plano(client, user)
    ativo = itens[0]
    assert _submeter(client, session_id, ativo, "errado-xyz", submission_id="s1").status_code == 200
    reparo = _submeter(client, session_id, ativo, "ainda-errado", submission_id="s2", repair=True)
    assert reparo.status_code == 200, reparo.text
    assert reparo.json()["evidence_state"] == "verificada"
    assert reparo.json()["score"] == 0.0
    assert _item_ativo(client)["rung"] == 1


def test_reparo_sem_evidencia_anterior_422(client):
    """(2e2)(iv) `repair: true` sem evidencia errada anterior -> 422
    `repair_sem_evidencia_anterior`."""
    user = _aluno(client)
    session_id, itens, _ = _abrir_plano(client, user)
    ativo = itens[0]
    resp = _submeter(
        client,
        session_id,
        ativo,
        _chave_de(str(ativo["item_id"])),
        submission_id="s1",
        repair=True,
    )
    assert resp.status_code == 422, resp.text
    assert resp.json()["detail"]["reason"] == "repair_sem_evidencia_anterior"
    assert _tentativas(user["id"]) == []


def test_mesma_submission_id_com_repair_invertido_409(client):
    """(2e2)(v) A MESMA `submission_id` com o `repair` LIGADO onde estava
    DESLIGADO -> 409 `submission_id_conflitante`."""
    user = _aluno(client)
    session_id, itens, _ = _abrir_plano(client, user)
    ativo = itens[0]
    assert _submeter(
        client, session_id, ativo, "errado-xyz", submission_id="s1"
    ).status_code == 200
    conflito = _submeter(
        client, session_id, ativo, "errado-xyz", submission_id="s1", repair=True
    )
    assert conflito.status_code == 409, conflito.text
    assert conflito.json()["detail"]["reason"] == "submission_id_conflitante"
    assert len(_tentativas(user["id"])) == 1


def test_reparo_em_item_nao_ativo_409(client):
    """(2e2)(vi) `repair: true` num item que JA NAO e o ativo -> 409
    `item_nao_ativo`."""
    user = _aluno(client)
    session_id, itens, _ = _abrir_plano(client, user)
    ativo = itens[0]
    assert _submeter(
        client, session_id, ativo, "errado-xyz", submission_id="s1"
    ).status_code == 200
    # O `skip` avanca o cursor: a ocorrencia deixa de ser a ativa.
    skip = client.post(
        "/api/learning/plan/skip",
        json={"session_id": int(session_id), "occurrence_id": ativo["occurrence_id"]},
    )
    assert skip.status_code == 200, skip.text
    reparo = _submeter(
        client, session_id, ativo, "tentativa", submission_id="s2", repair=True
    )
    assert reparo.status_code == 409, reparo.text
    assert reparo.json()["detail"]["reason"] == "item_nao_ativo"


def test_skip_depois_do_reparo_valido_avanca_o_cursor(client):
    """(2e2)(vii) Depois do reparo VALIDO, o `plan/skip` avanca o cursor
    sem evidencia nova."""
    user = _aluno(client)
    session_id, itens, _ = _abrir_plano(client, user)
    ativo = itens[0]
    item_id = str(ativo["item_id"])
    assert _submeter(client, session_id, ativo, "errado-xyz", submission_id="s1").status_code == 200
    assert _submeter(
        client, session_id, ativo, _chave_de(item_id), submission_id="s2", repair=True
    ).status_code == 200
    skip = client.post(
        "/api/learning/plan/skip",
        json={"session_id": int(session_id), "occurrence_id": ativo["occurrence_id"]},
    )
    assert skip.status_code == 200, skip.text
    assert _item_ativo(client)["occurrence_id"] != ativo["occurrence_id"]
    assert len(_tentativas(user["id"])) == 2


def test_reparo_com_evidencia_desconhecida_nao_resolve(client):
    """(2e2)(viii2) Um reparo com evidencia `desconhecida` (prova de
    baixa confianca) NAO resolve o reparo: o degrau fica intacto e o
    `repair_state` continua `pendente`."""
    user = _aluno(client)
    session_id, itens, _ = _abrir_plano(client, user)
    ativo = itens[0]
    item_id = str(ativo["item_id"])
    assert _submeter(client, session_id, ativo, "errado-xyz", submission_id="s1").status_code == 200
    # Uma prova de STT de BAIXA confianca (0.5): a prova e valida, mas
    # a baixa confianca rebaixa a evidencia (P6) — nunca 422.
    prova_id = _prova_stt(
        user["id"], int(session_id), _chave_de(item_id), confidence=0.5, client_turn_id="s2"
    )
    reparo = _submeter(
        client,
        session_id,
        ativo,
        _chave_de(item_id),
        submission_id="s2",
        action="transcricao",
        stt_proof_id=prova_id,
        repair=True,
    )
    assert reparo.status_code == 200, reparo.text
    corpo = reparo.json()
    assert corpo["evidence_state"] == "desconhecida"
    assert corpo["score"] == 1.0
    # O degrau NAO se move (a evidencia nao demonstra reparo).
    assert _item_ativo(client)["rung"] == 0
    assert _item_ativo(client)["repair_state"] == "pendente"


# ---------------------------------------------------------------------------
# A SONDAGEM: o `kind` vem da OCORRENCIA, nao do `item_id`
# ---------------------------------------------------------------------------


def _injetar_sondagem(session_id, item_id="A2-U1-s1-i1", unit_id="A2-U1",
                       step_id="A2-U1-s1"):
    """Poe uma ocorrência de SONDAGEM como item ATIVO do plano.

    A sondagem e um item fechado da FAIXA SEGUINTE (o `item_id` e da
    unidade seguinte): derivar o `kind` do `item_id` faria a tentativa
    entrar na bateria da faixa atual (regra 14 (d)/15).
    """
    conn = db.get_connection()
    try:
        with conn:
            linha = conn.execute(
                "SELECT assignment_json FROM learning_sessions WHERE id = ?",
                (int(session_id),),
            ).fetchone()
            assignment = json.loads(linha["assignment_json"])
            assignment["itens"] = [
                {
                    "kind": "sondagem",
                    "item_id": item_id,
                    "opportunity_id": None,
                    "unit_id": unit_id,
                    "step_id": step_id,
                    "estimated_min": 2,
                    "item_kind": "verificada",
                    "variante": "normal",
                    "occurrence_id": "occ-sondagem",
                }
            ]
            assignment["cursor"] = 0
            conn.execute(
                "UPDATE learning_sessions SET assignment_json = ? WHERE id = ?",
                (json.dumps(assignment, ensure_ascii=False, sort_keys=True), int(session_id)),
            )
    finally:
        conn.close()
    return {"occurrence_id": "occ-sondagem", "item_id": item_id}


def test_sondagem_deriva_o_kind_da_ocorrencia(client):
    """A SONDAGEM: o `kind` gravado e `'sondagem'` (pela OCORRENCIA) e
    o `details_json` carrega o marcador `sondagem` — a tentativa NAO
    entra na bateria da faixa atual."""
    user = _aluno(client)
    session_id, itens, _ = _abrir_plano(client, user)
    sondagem = _injetar_sondagem(session_id)
    resp = _submeter(
        client,
        session_id,
        sondagem,
        _chave_de(str(sondagem["item_id"])),
        submission_id="s1",
    )
    assert resp.status_code == 200, resp.text
    corpo = resp.json()
    assert corpo["evidence_state"] == "verificada"
    assert corpo["score"] == 1.0
    assert corpo["unit_id"] == "A2-U1"
    linhas = _tentativas(user["id"])
    assert len(linhas) == 1
    assert linhas[0]["kind"] == "sondagem"
    detalhes = json.loads(linhas[0]["details_json"])
    assert "sondagem" in detalhes
    assert detalhes["sondagem"]["evidence_state"] == "verificada"
    assert detalhes["sondagem"]["score"] == 1.0
    # A sondagem NAO entra na bateria da faixa atual (regra 15).
    from app import level as _level

    conn = db.get_connection()
    try:
        linhas_sessao = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM attempts WHERE session_id = ?", (int(session_id),)
            ).fetchall()
        ]
    finally:
        conn.close()
    assert _level._bateria(linhas_sessao)["itens"] == 0


# ---------------------------------------------------------------------------
# (12) O CONTRATO do STT
# ---------------------------------------------------------------------------


def _prova_stt(user_id, session_id, texto, *, confidence=0.9, client_turn_id=None):
    """Grava um comprovante de STT (o produtor e o `/api/stt`; aqui o
    teste monta a linha para os casos de prova)."""
    conn = db.get_connection()
    try:
        with conn:
            proof_id = db.create_stt_proof(
                user_id,
                scoring.text_hash(texto),
                confidence,
                client_turn_id=client_turn_id,
                session_id=int(session_id),
                now=T0,
            )
        return proof_id
    finally:
        conn.close()


def test_prova_valida_de_item_fechado_fica_verificada(client):
    """(12a)/(P3) A prova valida e INTACTA classifica pelo TIPO do item
    (item fechado -> `verificada`) e grava `origin='fala'`."""
    user = _aluno(client)
    session_id, itens, _ = _abrir_plano(client, user)
    ativo = itens[0]
    item_id = str(ativo["item_id"])
    prova_id = _prova_stt(
        user["id"], session_id, _chave_de(item_id), confidence=0.9, client_turn_id="s1"
    )
    resp = _submeter(
        client,
        session_id,
        ativo,
        _chave_de(item_id),
        submission_id="s1",
        action="transcricao",
        stt_proof_id=prova_id,
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["evidence_state"] == "verificada"
    linhas = _tentativas(user["id"])
    detalhes = json.loads(linhas[0]["details_json"])
    assert detalhes.get("origin") == "fala"
    assert linhas[0]["stt_proof_id"] == prova_id
    # A prova foi CONSUMIDA.
    conn = db.get_connection()
    try:
        prova = db.get_stt_proof(prova_id)
    finally:
        conn.close()
    assert prova["consumed_at"] is not None


def test_fala_integra_de_item_livre_da_praticada(client):
    """(12a) A fala INTEGRA (prova valida, `text_hash` igual e
    `confidence >= 0.75`) num item de PRODUCAO LIVRE ->
    `evidence_state='praticada'` (sem nota)."""
    user = _aluno(client)
    session_id, itens, _ = _abrir_plano(client, user)
    # Um item de PRODUCAO (aberto, sem gabarito): o `s3` guiado. Ele
    # so fica ATIVO depois de os itens fechados da frente serem
    # respondidos (o cursor e uma posicao na lista achatada).
    livre = None
    for item in itens:
        if item.get("item_kind") == "praticada":
            livre = item
            break
    assert livre is not None, itens
    _avancar_ate(client, session_id, itens, livre)
    texto = "my free production in english"
    prova_id = _prova_stt(user["id"], session_id, texto, confidence=0.9, client_turn_id="s1")
    resp = _submeter(
        client,
        session_id,
        livre,
        texto,
        submission_id="s1",
        action="transcricao",
        stt_proof_id=prova_id,
    )
    assert resp.status_code == 200, resp.text
    corpo = resp.json()
    assert corpo["evidence_state"] == "praticada"
    assert corpo["score"] is None  # producao livre NAO tem nota
    # A chave (o gabarito) NUNCA sai em item de producao.
    assert "answer_key" not in corpo
    detalhes = json.loads(_tentativas(user["id"])[-1]["details_json"])
    assert detalhes.get("origin") == "fala"


def test_voz_de_confianca_baixa_em_item_livre_da_desconhecida(client):
    """(2d) O item `praticada` de voz com comprovante de
    `confidence=0.5` -> `evidence_state='desconhecida'`, sem credito."""
    user = _aluno(client)
    session_id, itens, _ = _abrir_plano(client, user)
    livre = None
    for item in itens:
        if item.get("item_kind") == "praticada":
            livre = item
            break
    assert livre is not None, itens
    _avancar_ate(client, session_id, itens, livre)
    texto = "my free production in english"
    prova_id = _prova_stt(user["id"], session_id, texto, confidence=0.5, client_turn_id="s1")
    resp = _submeter(
        client,
        session_id,
        livre,
        texto,
        submission_id="s1",
        action="transcricao",
        stt_proof_id=prova_id,
    )
    assert resp.status_code == 200, resp.text
    corpo = resp.json()
    assert corpo["evidence_state"] == "desconhecida"
    assert corpo["score"] is None
    detalhes = json.loads(_tentativas(user["id"])[-1]["details_json"])
    assert detalhes.get("confidence_low") is True
    # Sem credito: o passo `s3` NAO fica `concluido_praticado` (a
    # evidencia `desconhecida` nao e entrega).
    detalhe = client.get("/api/learning/units/A1-U1").json()
    estados = {p["step_id"]: p["estado"] for p in detalhe["steps"]}
    assert estados[str(livre["step_id"])] != "concluido_praticado"


def test_texto_editado_da_desconhecida_com_edited(client):
    """(12b)/(P4) O texto EDITADO -> `desconhecida` + `edited=True`."""
    user = _aluno(client)
    session_id, itens, _ = _abrir_plano(client, user)
    ativo = itens[0]
    item_id = str(ativo["item_id"])
    prova_id = _prova_stt(
        user["id"], session_id, "texto-reconhecido", confidence=0.9, client_turn_id="s1"
    )
    resp = _submeter(
        client,
        session_id,
        ativo,
        _chave_de(item_id),
        submission_id="s1",
        action="transcricao",
        stt_proof_id=prova_id,
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["evidence_state"] == "desconhecida"
    detalhes = json.loads(_tentativas(user["id"])[0]["details_json"])
    assert detalhes.get("edited") is True


def test_prova_ausente_da_desconhecida_sem_rejeitar(client):
    """(12c)/(P5) A prova AUSENTE -> `desconhecida` (o payload NAO e
    rejeitado)."""
    user = _aluno(client)
    session_id, itens, _ = _abrir_plano(client, user)
    ativo = itens[0]
    resp = _submeter(
        client,
        session_id,
        ativo,
        _chave_de(str(ativo["item_id"])),
        submission_id="s1",
        action="transcricao",
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["evidence_state"] == "desconhecida"


def test_prova_invalida_422_e_nada_gravado(client):
    """(12d)/(P2) A prova INFORMADA e INVALIDA -> 422 e nada gravado."""
    user = _aluno(client)
    session_id, itens, _ = _abrir_plano(client, user)
    ativo = itens[0]
    item_id = str(ativo["item_id"])
    # (i) INEXISTENTE
    resp = _submeter(
        client,
        session_id,
        ativo,
        _chave_de(item_id),
        submission_id="s1",
        action="transcricao",
        stt_proof_id="proof-inexistente",
    )
    assert resp.status_code == 422, resp.text
    # (ii) DE OUTRO USUARIO
    with TestClient(app) as outro:
        bruno = _aluno(outro, email="bruno@example.com", nome="Bruno")
        prova_alheia = _prova_stt(bruno["id"], session_id, _chave_de(item_id), client_turn_id="s2")
    resp = _submeter(
        client,
        session_id,
        ativo,
        _chave_de(item_id),
        submission_id="s2",
        action="transcricao",
        stt_proof_id=prova_alheia,
    )
    assert resp.status_code == 422, resp.text
    # (iii) DE OUTRO `client_turn_id`
    prova_turno = _prova_stt(user["id"], session_id, _chave_de(item_id), client_turn_id="outro")
    resp = _submeter(
        client,
        session_id,
        ativo,
        _chave_de(item_id),
        submission_id="s3",
        action="transcricao",
        stt_proof_id=prova_turno,
    )
    assert resp.status_code == 422, resp.text
    # (iv) DE OUTRA `session_id` — a prova e amarrada a outra sessao
    # (a do dia seguinte). O `plan/start` do dia seguinte ENCERRA a
    # sessao de hoje (rollover), entao a prova de outra sessao e
    # testada numa sessao ABERTA (a de hoje) com a prova amarrada a
    # uma sessao de OUTRO dia.
    outra_sessao = _sessao_de_plano_de_outro_dia(client, user)
    prova_sessao = _prova_stt(
        user["id"], outra_sessao, _chave_de(item_id), client_turn_id="s4"
    )
    # A sessao de hoje foi encerrada pelo rollover -> 409 `sessao_encerrada`
    # (a guarda P1 vem ANTES da prova — e a ordem normativa).
    resp = _submeter(
        client,
        session_id,
        ativo,
        _chave_de(item_id),
        submission_id="s4",
        action="transcricao",
        stt_proof_id=prova_sessao,
    )
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"]["reason"] == "sessao_encerrada"
    # NADA foi gravado.
    assert _tentativas(user["id"]) == []


def test_prova_de_outra_session_id_422(client):
    """(12d)/(P2) A prova amarrada a OUTRA sessao (que esta ABERTA) ->
    422 e nada gravado."""
    user = _aluno(client)
    session_id, itens, _ = _abrir_plano(client, user)
    ativo = itens[0]
    item_id = str(ativo["item_id"])
    # Uma SEGUNDA sessao de plano ABERTA (a sessao de CHAT do aluno: o
    # `plan_id` dela e NULL, mas ela e uma sessao do mesmo usuario).
    conn = db.get_connection()
    try:
        with conn:
            cur = conn.execute(
                "INSERT INTO learning_sessions (user_id, titulo, criado_em,"
                " atualizado_em, status, assignment_json)"
                " VALUES (?, 'chat', ?, ?, 'em_andamento', '{}')",
                (int(user["id"]), _iso(T0), _iso(T0)),
            )
            outra_sessao = int(cur.lastrowid)
    finally:
        conn.close()
    prova_sessao = _prova_stt(
        user["id"], outra_sessao, _chave_de(item_id), client_turn_id="s1"
    )
    resp = _submeter(
        client,
        session_id,
        ativo,
        _chave_de(item_id),
        submission_id="s1",
        action="transcricao",
        stt_proof_id=prova_sessao,
    )
    assert resp.status_code == 422, resp.text
    assert _tentativas(user["id"]) == []


def test_prova_ja_consumida_422(client):
    """(12d)/(P2) A prova JA CONSUMIDA por outra `submission_id` -> 422
    (reuso indevido) e nada novo gravado."""
    user = _aluno(client)
    session_id, itens, _ = _abrir_plano(client, user)
    ativo = itens[0]
    item_id = str(ativo["item_id"])
    prova_ok = _prova_stt(user["id"], session_id, _chave_de(item_id), client_turn_id="s1")
    assert _submeter(
        client,
        session_id,
        ativo,
        _chave_de(item_id),
        submission_id="s1",
        action="transcricao",
        stt_proof_id=prova_ok,
    ).status_code == 200
    # A MESMA prova numa `submission_id` NOVA -> 422 (a prova e
    # consumida; o reuso e indevido).
    resp = _submeter(
        client,
        session_id,
        ativo,
        _chave_de(item_id),
        submission_id="s2",
        action="transcricao",
        stt_proof_id=prova_ok,
    )
    assert resp.status_code == 422, resp.text
    assert len(_tentativas(user["id"])) == 1


def test_action_texto_com_prova_422_proof_not_allowed(client):
    """(2d2b) `action='texto'` COM `stt_proof_id` -> 422
    `proof_not_allowed` e nada gravado."""
    user = _aluno(client)
    session_id, itens, _ = _abrir_plano(client, user)
    ativo = itens[0]
    item_id = str(ativo["item_id"])
    prova_id = _prova_stt(user["id"], session_id, _chave_de(item_id), client_turn_id="s1")
    resp = _submeter(
        client,
        session_id,
        ativo,
        _chave_de(item_id),
        submission_id="s1",
        action="texto",
        stt_proof_id=prova_id,
    )
    assert resp.status_code == 422, resp.text
    assert resp.json()["detail"]["reason"] == "proof_not_allowed"
    assert _tentativas(user["id"]) == []


def test_confianca_baixa_da_desconhecida_sem_422(client):
    """(12f)/(P6) `confidence < 0.75` -> `desconhecida` (NUNCA 422) e o
    score deterministico do item fechado continua."""
    user = _aluno(client)
    session_id, itens, _ = _abrir_plano(client, user)
    ativo = itens[0]
    item_id = str(ativo["item_id"])
    prova_id = _prova_stt(
        user["id"], session_id, _chave_de(item_id), confidence=0.5, client_turn_id="s1"
    )
    resp = _submeter(
        client,
        session_id,
        ativo,
        _chave_de(item_id),
        submission_id="s1",
        action="transcricao",
        stt_proof_id=prova_id,
    )
    assert resp.status_code == 200, resp.text
    corpo = resp.json()
    assert corpo["evidence_state"] == "desconhecida"
    assert corpo["score"] == 1.0
    detalhes = json.loads(_tentativas(user["id"])[-1]["details_json"])
    assert detalhes.get("confidence_low") is True


def test_replay_tem_precedencia_sobre_a_sessao_encerrada(client):
    """(12e2) O reenvio EXATO (mesma `submission_id` + mesma prova) e
    verificado PRIMEIRO: devolve 200 com a tentativa existente, mesmo
    depois do `plan/finish` (a idempotencia vence o 409)."""
    user = _aluno(client)
    session_id, itens, _ = _abrir_plano(client, user)
    ativo = itens[0]
    item_id = str(ativo["item_id"])
    prova_id = _prova_stt(user["id"], session_id, _chave_de(item_id), client_turn_id="s1")
    primeiro = _submeter(
        client,
        session_id,
        ativo,
        _chave_de(item_id),
        submission_id="s1",
        action="transcricao",
        stt_proof_id=prova_id,
    )
    assert primeiro.status_code == 200, primeiro.text
    assert client.post(
        "/api/learning/plan/finish", json={"session_id": int(session_id)}
    ).status_code == 200
    # O replay EXATO: 200, a tentativa existente e NENHUMA linha nova.
    replay = _submeter(
        client,
        session_id,
        ativo,
        _chave_de(item_id),
        submission_id="s1",
        action="transcricao",
        stt_proof_id=prova_id,
    )
    assert replay.status_code == 200, replay.text
    assert replay.json()["evidence_state"] == "verificada"
    assert len(_tentativas(user["id"])) == 1
    # Uma submissao NOVA (nova `submission_id`) na sessao encerrada ->
    # 409 e nada gravado.
    nova = _submeter(
        client,
        session_id,
        ativo,
        _chave_de(item_id),
        submission_id="s2",
        action="transcricao",
        stt_proof_id=prova_id,
    )
    assert nova.status_code == 409, nova.text
    assert nova.json()["detail"]["reason"] == "sessao_encerrada"
    assert len(_tentativas(user["id"])) == 1


def test_reuso_da_prova_422_e_replay_idempotente(client):
    """(12e) O replay da MESMA prova e idempotente; a MESMA prova numa
    `submission_id` NOVA -> 422 (reuso indevido)."""
    user = _aluno(client)
    session_id, itens, _ = _abrir_plano(client, user)
    ativo = itens[0]
    item_id = str(ativo["item_id"])
    prova_id = _prova_stt(user["id"], session_id, _chave_de(item_id), client_turn_id="s1")
    primeiro = _submeter(
        client,
        session_id,
        ativo,
        _chave_de(item_id),
        submission_id="s1",
        action="transcricao",
        stt_proof_id=prova_id,
    )
    assert primeiro.status_code == 200, primeiro.text
    replay = _submeter(
        client,
        session_id,
        ativo,
        _chave_de(item_id),
        submission_id="s1",
        action="transcricao",
        stt_proof_id=prova_id,
    )
    assert replay.status_code == 200, replay.text
    assert len(_tentativas(user["id"])) == 1
    reuso = _submeter(
        client,
        session_id,
        ativo,
        _chave_de(item_id),
        submission_id="s2",
        action="transcricao",
        stt_proof_id=prova_id,
    )
    assert reuso.status_code == 422, reuso.text
    assert len(_tentativas(user["id"])) == 1


def test_hash_do_texto_e_normalizado_no_servidor(client):
    """(12g) O `text_hash` normaliza caixa/espaco/pontuacao final (o
    mesmo texto com essas diferencas tem o MESMO hash)."""
    user = _aluno(client)
    session_id, itens, _ = _abrir_plano(client, user)
    ativo = itens[0]
    item_id = str(ativo["item_id"])
    chave = _chave_de(item_id)
    prova_id = _prova_stt(user["id"], session_id, chave, confidence=0.9, client_turn_id="s1")
    # O texto enviado com CAIXA diferente e ponto final: o hash bate.
    texto = chave.upper() + "."
    resp = _submeter(
        client,
        session_id,
        ativo,
        texto,
        submission_id="s1",
        action="transcricao",
        stt_proof_id=prova_id,
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["evidence_state"] == "verificada"
    detalhes = json.loads(_tentativas(user["id"])[0]["details_json"])
    assert "edited" not in detalhes


# ---------------------------------------------------------------------------
# (12) A EMISSAO do comprovante (`POST /api/stt`)
# ---------------------------------------------------------------------------


def _wav_bytes(seconds=0.2, rate=16000):
    import io
    import wave

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(b"\x00\x00" * int(seconds * rate))
    return buf.getvalue()


@pytest.fixture()
def fake_engine(monkeypatch):
    """O engine do STT sem faster-whisper (o texto e fixo)."""
    import math

    from app import stt

    class _Segment:
        def __init__(self, text):
            self.text = text
            self.start = 0.0
            self.end = 1.0
            self.avg_logprob = math.log(0.9)

    class _Info:
        language = "en"

    class _Model:
        def transcribe(self, wav_path, language=None, beam_size=5):
            return iter([_Segment("hello there")]), _Info()

    class _Engine:
        def transcribe(self, wav_path, language=None):
            raw = stt.LocalWhisperEngine._transcribe_once(self, _Model(), wav_path, language)
            return {**raw, "device": "cpu"}

    monkeypatch.setattr(stt, "_engine", _Engine())
    return _Engine()


def test_stt_sem_session_id_fica_no_shape_legado(client, fake_engine):
    """(12) O `/api/stt` SEM `session_id` -> o shape legado byte-a-byte
    (as chaves `stt_proof_id`/`text_hash` sao OMITIDAS, nunca `None`)."""
    _aluno(client)
    resp = client.post(
        "/api/stt",
        files={"file": ("clip.webm", _wav_bytes(), "audio/webm")},
    )
    assert resp.status_code == 200, resp.text
    corpo = resp.json()
    assert set(corpo) == {
        "transcript",
        "lang_detected",
        "confidence",
        "needs_confirmation",
        "device",
    }


def test_stt_com_session_id_emite_o_comprovante(client, fake_engine):
    """(12) O `/api/stt` COM `session_id` valido -> grava a linha em
    `stt_proofs` e devolve `stt_proof_id` + `text_hash` (calculados NO
    SERVIDOR)."""
    user = _aluno(client)
    session_id, itens, _ = _abrir_plano(client, user)
    resp = client.post(
        "/api/stt",
        params={"session_id": int(session_id), "client_turn_id": "turn-1"},
        files={"file": ("clip.webm", _wav_bytes(), "audio/webm")},
    )
    assert resp.status_code == 200, resp.text
    corpo = resp.json()
    assert corpo["stt_proof_id"]
    assert corpo["text_hash"] == scoring.text_hash(corpo["transcript"])
    conn = db.get_connection()
    try:
        linha = conn.execute(
            "SELECT * FROM stt_proofs WHERE id = ?", (corpo["stt_proof_id"],)
        ).fetchone()
    finally:
        conn.close()
    assert linha is not None
    assert int(linha["user_id"]) == int(user["id"])
    assert int(linha["session_id"]) == int(session_id)
    assert linha["client_turn_id"] == "turn-1"
    assert linha["consumed_at"] is None


def test_stt_com_session_id_alheio_fica_no_shape_legado(client, fake_engine):
    """(12) O `/api/stt` COM uma `session_id` de OUTRO usuario -> o shape
    legado (sem prova): o campo e ADITIVO e opcional."""
    _aluno(client, email="ana@example.com")
    with TestClient(app) as outro:
        bruno = _aluno(outro, email="bruno@example.com", nome="Bruno")
        session_bruno, _, _ = _abrir_plano(outro, bruno)
    resp = client.post(
        "/api/stt",
        params={"session_id": int(session_bruno)},
        files={"file": ("clip.webm", _wav_bytes(), "audio/webm")},
    )
    assert resp.status_code == 200, resp.text
    corpo = resp.json()
    assert "stt_proof_id" not in corpo
    assert "text_hash" not in corpo


def test_a_prova_emitida_pelo_stt_e_aceita_pela_submissao(client, fake_engine):
    """(12a) A prova emitida pelo `/api/stt` e consumida pela submissao
    (o caminho do navegador: o STT emite, a tentativa encaminha)."""
    user = _aluno(client)
    session_id, itens, _ = _abrir_plano(client, user)
    ativo = itens[0]
    item_id = str(ativo["item_id"])
    resp_stt = client.post(
        "/api/stt",
        params={"session_id": int(session_id), "client_turn_id": "sub-1"},
        files={"file": ("clip.webm", _wav_bytes(), "audio/webm")},
    )
    corpo = resp_stt.json()
    # O texto reconhecido NAO e a chave curada: a prova e valida, mas o
    # texto enviado (a chave) diverge -> `desconhecida` + `edited=true`.
    resp = _submeter(
        client,
        session_id,
        ativo,
        _chave_de(item_id),
        submission_id="sub-1",
        action="transcricao",
        stt_proof_id=corpo["stt_proof_id"],
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["evidence_state"] == "desconhecida"
    detalhes = json.loads(_tentativas(user["id"])[0]["details_json"])
    assert detalhes.get("edited") is True


# ---------------------------------------------------------------------------
# (e) O VINCULO de sessao (o chat grava a unidade e o passo ativo)
# ---------------------------------------------------------------------------


def test_chat_avulso_fica_em_andamento_sem_plan_id(client, mock_llm):
    """(e) Uma sessao de CHAT avulsa (sem `plan_id`) fica com
    `status='em_andamento'` e SEM `plan_id` — e isso que a distingue da
    sessao de plano (nao aparece no `plan/current`, nao e encerrada
    pelo rollover, nao e avaliada pela faixa)."""
    user = _aluno(client)
    resp = client.post("/api/chat", json={"message_en": "Hello there"})
    assert resp.status_code == 200, resp.text
    session_id = resp.json()["session_id"]
    sessao = _sessao(user["id"], session_id)
    assert sessao["status"] == "em_andamento"
    assert sessao["plan_id"] is None
    # Ela NAO aparece no `plan/current`.
    assert client.get("/api/learning/plan/current").json()["sessao"] is None


def test_chat_na_sessao_de_plano_grava_a_unidade(client, mock_llm):
    """(e) O chat DENTRO de uma sessao de PLANO grava o `unit_id` da
    conversa e mantem o `step_id` ativo do plano — e o chat legado NAO
    grava `status`."""
    user = _aluno(client)
    session_id, itens, _ = _abrir_plano(client, user)
    resp = client.post(
        "/api/chat",
        json={
            "session_id": int(session_id),
            "message_en": "Hello there",
            "lesson_unit_id": "A1-U1",
        },
    )
    assert resp.status_code == 200, resp.text
    sessao = _sessao(user["id"], session_id)
    assert sessao["unit_id"] == "A1-U1"
    assert sessao["status"] == "em_andamento"
    assert sessao["plan_id"]


# ---------------------------------------------------------------------------
# (8) A rota LEGADA
# ---------------------------------------------------------------------------


def test_rota_legada_grava_manual_close_e_nao_domina(client):
    """(8) A rota legada continua, grava `kind='manual_close'` +
    `evidence_state='desconhecida'` e o `unit_status` NAO e `dominada`."""
    user = _aluno(client)
    resp = client.post(
        "/api/learning/attempts", json={"unit_id": "A1-U1", "status": "completed"}
    )
    assert resp.status_code == 200, resp.text
    corpo = resp.json()
    assert corpo["acertos"] == 1
    assert corpo["total"] == 1
    assert corpo["unit_status"] != "dominada"
    linhas = _tentativas(user["id"])
    assert len(linhas) == 1
    assert linhas[0]["kind"] == "manual_close"
    assert linhas[0]["evidence_state"] == "desconhecida"
    assert linhas[0]["acertos"] == 1
    assert linhas[0]["total"] == 1


def test_rota_legada_preserva_o_path(client):
    """(8) `GET /api/learning/path` continua com `A1-U1 == "concluida"`
    (o `tests/test_redesign3.py` continua verde e inalterado)."""
    _aluno(client)
    client.post("/api/learning/attempts", json={"unit_id": "A1-U1", "status": "started"})
    client.post("/api/learning/attempts", json={"unit_id": "A1-U1", "status": "completed"})
    st = {u["id"]: u["status"] for u in client.get("/api/learning/path").json()["units"]}
    assert st["A1-U1"] == "concluida"
    assert st["A1-U2"] == "em_andamento"


def test_evidence_nova_nao_marca_a_unidade_no_path(client):
    """(8) Uma evidencia NOVA `verificada` NAO marca a unidade como
    `concluida` na rota legada (o filtro e DENTRO da selecao)."""
    user = _aluno(client)
    # O `manual_close` legado marca a unidade como concluida no path.
    client.post("/api/learning/attempts", json={"unit_id": "A1-U1", "status": "completed"})
    st = {u["id"]: u["status"] for u in client.get("/api/learning/path").json()["units"]}
    assert st["A1-U1"] == "concluida"
    # Uma evidencia nova (posterior) NAO faz a linha legada sumir.
    session_id, itens, _ = _abrir_plano(client, user)
    ativo = itens[0]
    assert _submeter(
        client, session_id, ativo, _chave_de(str(ativo["item_id"])), submission_id="s1"
    ).status_code == 200
    st = {u["id"]: u["status"] for u in client.get("/api/learning/path").json()["units"]}
    assert st["A1-U1"] == "concluida"


def test_nao_existe_rota_de_close(client):
    """(8) Nenhuma rota `/units/{id}/close` foi inventada."""
    resp = client.post("/api/learning/units/A1-U1/close", json={})
    assert resp.status_code in (404, 405), resp.status_code


# ---------------------------------------------------------------------------
# (9) O DETALHE da unidade
# ---------------------------------------------------------------------------


def test_detalhe_da_unidade_com_o_estado_por_passo(client):
    """(9) `GET /api/learning/units/A1-U1` -> `status` e o estado por
    passo coerentes com o que foi gravado."""
    user = _aluno(client)
    session_id, itens, _ = _abrir_plano(client, user)
    antes = client.get("/api/learning/units/A1-U1").json()
    assert antes["status"] in ("nao_iniciada", "em_andamento")
    assert [p["step_id"] for p in antes["steps"]] == [
        "A1-U1-s1",
        "A1-U1-s2",
        "A1-U1-s3",
        "A1-U1-s4",
    ]
    estados = {p["step_id"]: p["estado"] for p in antes["steps"]}
    assert estados["A1-U1-s1"] == "pendente"
    assert estados["A1-U1-s4"] == "nao_verificavel"
    # Um item fechado CERTO no `s1` deixa o passo `em_andamento` (faltam
    # os outros itens do passo).
    ativo = itens[0]
    assert _submeter(
        client, session_id, ativo, _chave_de(str(ativo["item_id"])), submission_id="s1"
    ).status_code == 200
    depois = client.get("/api/learning/units/A1-U1").json()
    estados = {p["step_id"]: p["estado"] for p in depois["steps"]}
    assert estados[ativo["step_id"]] == "em_andamento"
    assert depois["status"] == "em_andamento"
    # O gabarito NUNCA sai no detalhe.
    serial = json.dumps(depois, ensure_ascii=False)
    assert "answer_key" not in serial


# ---------------------------------------------------------------------------
# (11) O CICLO PUBLICO do dominio (sem INSERT direto em `attempts`)
# ---------------------------------------------------------------------------


def _executar_bateria(client, session_id, itens):
    """Executa todos os itens `verificada` da tarefa `new` (a bateria)."""
    for indice, item in enumerate(itens):
        if item.get("item_kind") != "verificada":
            continue
        resp = _submeter(
            client,
            session_id,
            item,
            _chave_de(str(item["item_id"])),
            submission_id=f"bat-{indice}",
        )
        assert resp.status_code == 200, resp.text


def _executar_s3(client, session_id, itens):
    """Executa o `s3` (pratica guiada) da tarefa `new`."""
    for indice, item in enumerate(itens):
        if item.get("item_kind") != "praticada":
            continue
        resp = _submeter(
            client, session_id, item, "my answer in english", submission_id=f"prat-{indice}"
        )
        assert resp.status_code == 200, resp.text
        return item
    raise AssertionError(f"o plano nao tem item praticada: {itens}")


def test_ciclo_publico_do_dominio_com_duas_praticas_do_s4(client, monkeypatch):
    """(11) O ciclo do dominio: a bateria + o `s3` -> (dia seguinte) a
    oferta O2 do `s4` -> (outro dia) a oferta O3 do `s4` ->
    `GET /api/learning/units/A1-U1` mostra `status == 'dominada'`.

    O roteiro NAO usa INSERT direto em `attempts`: tudo passa pelas
    rotas HTTP.
    """
    import app.learning as learn

    user = _aluno(client)
    session_id, itens, _ = _abrir_plano(client, user)
    _executar_bateria(client, session_id, itens)
    _executar_s3(client, session_id, itens)
    assert client.post(
        "/api/learning/plan/finish", json={"session_id": int(session_id)}
    ).status_code == 200

    # O dia seguinte: o plano oferece o `repeat` do `s4` (oferta O2).
    T1 = T0 + DIA
    monkeypatch.setattr(learn, "_relogio_do_servidor", lambda: T1)
    session2, itens2, _ = _abrir_plano(client, user)
    s4 = [i for i in itens2 if str(i.get("step_id") or "").endswith("-s4")]
    assert s4, itens2
    resp = _submeter(
        client, session2, s4[0], "my free production", submission_id="s4-1"
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["evidence_state"] == "praticada"
    assert resp.json()["score"] is None  # producao livre NAO tem nota
    assert client.post(
        "/api/learning/plan/finish", json={"session_id": int(session2)}
    ).status_code == 200
    # A unidade A1-U1 tem 1 `praticada` do `s4` (falta a 2a, em outro dia).
    detalhe = client.get("/api/learning/units/A1-U1").json()
    assert detalhe["status"] == "em_andamento", detalhe

    # O dia seguinte (>= UNIT_SPACING_HOURS): a oferta O3 do `s4`.
    T2 = T1 + DIA
    monkeypatch.setattr(learn, "_relogio_do_servidor", lambda: T2)
    session3, itens3, _ = _abrir_plano(client, user)
    s4b = [i for i in itens3 if str(i.get("step_id") or "").endswith("-s4")]
    assert s4b, itens3
    resp = _submeter(
        client, session3, s4b[0], "my second free production", submission_id="s4-2"
    )
    assert resp.status_code == 200, resp.text
    assert client.post(
        "/api/learning/plan/finish", json={"session_id": int(session3)}
    ).status_code == 200
    # (11g) A consulta e ao DETALHE DA UNIDADE (a `plan/current` nao
    # provaria nada depois do `finish`).
    detalhe = client.get("/api/learning/units/A1-U1").json()
    assert detalhe["status"] == "dominada", detalhe
    estados = {p["step_id"]: p["estado"] for p in detalhe["steps"]}
    assert estados["A1-U1-s4"] == "concluido_praticado"


def test_contra_teste_praticada_do_s3_nao_domina(client, monkeypatch):
    """(11h)/(11h2) O contra-teste: a 2a pratica sendo do `s3` (pratica
    guiada) em vez do `s4` -> a unidade NAO vira `dominada` (a
    `praticada` guiada NUNCA conta para o dominio — regra 2).

    O roteiro usa o `skip` da oferta O3 (o item ativo): o cursor avanca
    EXATAMENTE 1 posicao e NENHUMA evidencia nova e gravada. As DUAS
    praticas da unidade ficam (uma do `s4` — a oferta O2 — e uma do `s3`
    — a pratica guiada) e o detalhe da unidade devolve
    `status == 'em_andamento'`.
    """
    import app.learning as learn

    user = _aluno(client)
    session_id, itens, _ = _abrir_plano(client, user)
    _executar_bateria(client, session_id, itens)
    _executar_s3(client, session_id, itens)
    assert client.post(
        "/api/learning/plan/finish", json={"session_id": int(session_id)}
    ).status_code == 200
    # O dia seguinte: a oferta O2 (o `repeat` do `s4`).
    T1 = T0 + DIA
    monkeypatch.setattr(learn, "_relogio_do_servidor", lambda: T1)
    session2, itens2, _ = _abrir_plano(client, user)
    s4 = [i for i in itens2 if str(i.get("step_id") or "").endswith("-s4")]
    assert s4, itens2
    assert _submeter(
        client, session2, s4[0], "my free production", submission_id="s4-1"
    ).status_code == 200
    assert client.post(
        "/api/learning/plan/finish", json={"session_id": int(session2)}
    ).status_code == 200
    # A unidade tem DUAS praticas (uma do `s4` e uma do `s3`) e NAO e
    # `dominada` (o dominio exige DUAS `praticada` do `s4`).
    detalhe = client.get("/api/learning/units/A1-U1").json()
    assert detalhe["status"] == "em_andamento", detalhe
    praticadas = [
        linha
        for linha in _tentativas(user["id"])
        if linha["evidence_state"] == "praticada"
    ]
    assert len(praticadas) == 2, praticadas
    assert sorted(str(p["step_id"]) for p in praticadas) == ["A1-U1-s3", "A1-U1-s4"]

    # O dia seguinte: a oferta O3 e o item ATIVO. O `skip` conta
    # (cursor avanca EXATAMENTE 1 posicao, sem evidencia nova).
    T2 = T1 + DIA
    monkeypatch.setattr(learn, "_relogio_do_servidor", lambda: T2)
    session3, itens3, _ = _abrir_plano(client, user)
    s4b = [i for i in itens3 if str(i.get("step_id") or "").endswith("-s4")]
    assert s4b, itens3
    antes = len(_tentativas(user["id"]))
    skip = client.post(
        "/api/learning/plan/skip",
        json={"session_id": int(session3), "occurrence_id": s4b[0]["occurrence_id"]},
    )
    assert skip.status_code == 200, skip.text
    assert len(_tentativas(user["id"])) == antes
    # O item ativo mudou (o `skip` avancou o cursor).
    assert _item_ativo(client)["occurrence_id"] != s4b[0]["occurrence_id"]
    # A unidade continua `em_andamento` (a `praticada` guiada nunca
    # conta para o dominio).
    assert client.get("/api/learning/units/A1-U1").json()["status"] == "em_andamento"


def test_nenhum_insert_direto_em_attempts(client):
    """(11i) O numero de linhas em `attempts` cresce EXATAMENTE na
    quantidade de submissões feitas pela API."""
    user = _aluno(client)
    assert len(_tentativas(user["id"])) == 0
    session_id, itens, _ = _abrir_plano(client, user)
    ativo = itens[0]
    assert _submeter(
        client, session_id, ativo, _chave_de(str(ativo["item_id"])), submission_id="s1"
    ).status_code == 200
    assert len(_tentativas(user["id"])) == 1
    ativo2 = _item_ativo(client)
    assert _submeter(
        client, session_id, ativo2, _chave_de(str(ativo2["item_id"])), submission_id="s2"
    ).status_code == 200
    assert len(_tentativas(user["id"])) == 2


# ---------------------------------------------------------------------------
# A autenticacao e a validacao do request
# ---------------------------------------------------------------------------


def test_attempts_v2_sem_cookie_401(client):
    """Toda rota nova exige `get_current_user`."""
    resp = client.post("/api/learning/attempts/v2", json={})
    assert resp.status_code == 401, resp.text


def test_action_invalido_422(client):
    """`action` invalido -> 422."""
    user = _aluno(client)
    session_id, itens, _ = _abrir_plano(client, user)
    ativo = itens[0]
    resp = _submeter(
        client, session_id, ativo, "x", submission_id="s1", action="falou"
    )
    assert resp.status_code == 422, resp.text
    assert _tentativas(user["id"]) == []


def test_submission_id_obrigatorio_e_limitado(client):
    """`submission_id` e obrigatorio e tem no maximo 64 caracteres."""
    user = _aluno(client)
    session_id, itens, _ = _abrir_plano(client, user)
    ativo = itens[0]
    sem = client.post(
        "/api/learning/attempts/v2",
        json={
            "session_id": int(session_id),
            "occurrence_id": ativo["occurrence_id"],
            "item_id": str(ativo["item_id"]),
            "response": "x",
            "action": "texto",
        },
    )
    assert sem.status_code == 422, sem.text
    longo = _submeter(
        client, session_id, ativo, "x", submission_id="s" * 65
    )
    assert longo.status_code == 422, longo.text


# ---------------------------------------------------------------------------
# (REPARO) Os testes de REGRESSAO do verificador independente
# ---------------------------------------------------------------------------
#
# Os seis defeitos achados na auditoria (CONFIRMED 0.78):
#
# - D1 (GRAVE): o cursor REGRESSA (lost update) — o `assignment_json` era
#   lido FORA do lock e regravado DENTRO dele;
# - D2 (GRAVE): o degrau do ladder era gravado FORA da transacao — uma
#   falha deixava a evidencia do reparo COMMITADA sem degrau (e o
#   replay P0 nao curava);
# - D3 (MEDIO): o replay devolvia um corpo diferente do original (sem
#   `answer_key`, `unit_status`/`next_step_id` reais);
# - D4 (MEDIO): o `details_json` carregava o `option_index` (o indice da
#   opcao CORRETA = o gabarito em forma numerica);
# - D5 (MEDIO): uma entrega VAZIA em item de producao livre virava
#   `praticada` e DOMINAVA a unidade;
# - D7 (MENOR): o reparo podia ser repetido depois de um reparo VALIDO.


def _assignment_da_sessao(user_id, session_id):
    """O `assignment_json` da sessao (parseado)."""
    sessao = _sessao(user_id, session_id)
    return json.loads(sessao["assignment_json"])


def test_d1_o_cursor_nao_regressa_com_um_skip_concorrente(client, monkeypatch):
    """(D1) O cursor NAO REGRESSA: um `plan/skip` CONCORRENTE (que grava
    `cursor=2` entre a LEITURA do `assignment_json` e a GRAVACAO da
    submissao) nao pode ser sobrescrito por um `cursor=1` — nem o
    `status='pulado'` pode ser apagado.

    O `assignment_json` e RE-LIDO DENTRO do lock de escrita; o cursor
    gravado sai do estado lido DENTRO do lock. A leitura de fora do lock
    seria um LOST UPDATE.
    """
    import app.learning as learn

    user = _aluno(client)
    session_id, itens, _ = _abrir_plano(client, user)
    ativo = itens[0]

    # O `plan/skip` CONCORRENTE: uma escrita SEPARADA (outra conexao)
    # grava `cursor=2` e o `status='pulado'` entre a LEITURA (fora do
    # lock) e a GRAVACAO da submissao (dentro do lock).
    #
    # O ponto de injecao e a validacao da PROVA (o ultimo passo ANTES
    # do lock — tanto na versao antiga quanto na nova): e ali que a
    # janela do TOCTOU existe.
    original_validar = learn._validar_prova_v2
    injetado = {"feito": False}

    def _validar_com_skip(conn, **kwargs):
        if not injetado["feito"]:
            injetado["feito"] = True
            _skip_concorrente(user["id"], session_id)
        return original_validar(conn, **kwargs)

    monkeypatch.setattr(learn, "_validar_prova_v2", _validar_com_skip)

    resp = _submeter(
        client, session_id, ativo, _chave_de(str(ativo["item_id"])), submission_id="s1"
    )
    monkeypatch.setattr(learn, "_validar_prova_v2", original_validar)
    # O `skip` concorrente happened: o cursor esta em 2 e o item 0 esta
    # marcado como `pulado`.
    assignment = _assignment_da_sessao(user["id"], session_id)
    assert assignment["cursor"] == 2, assignment["cursor"]
    assert assignment["itens"][0].get("status") == "pulado", assignment["itens"][0]
    # A submissao NAO regravou o estado concorrente: o cursor nao
    # regrediu (2 -> 1 seria o LOST UPDATE) e o marcador do `skip`
    # sobreviveu.
    assert assignment["cursor"] >= 2, assignment["cursor"]
    assert assignment["itens"][0].get("status") == "pulado", assignment["itens"][0]
    # E o item cujo `occurrence_id` o request mandou NAO e mais o ativo
    # (o `skip` concorrente moveu o cursor): a submissao e recusada com
    # 409 `item_nao_ativo` e NADA e gravado.
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"]["reason"] == "item_nao_ativo"
    assert _tentativas(user["id"]) == []


def _skip_concorrente(user_id, session_id):
    """O `plan/skip` CONCORRENTE: grava `cursor=2` + `status='pulado'`
    numa CONEXAO SEPARADA (como um outro request faria)."""
    conn = db.get_connection()
    try:
        with conn:
            linha = conn.execute(
                "SELECT assignment_json FROM learning_sessions"
                " WHERE id = ? AND user_id = ?",
                (int(session_id), int(user_id)),
            ).fetchone()
            assignment = json.loads(linha["assignment_json"])
            assignment["itens"][0]["status"] = "pulado"
            assignment["itens"][1]["status"] = "pulado"
            assignment["cursor"] = 2
            conn.execute(
                "UPDATE learning_sessions SET assignment_json = ?"
                " WHERE id = ? AND user_id = ?",
                (
                    json.dumps(assignment, ensure_ascii=False, sort_keys=True),
                    int(session_id),
                    int(user_id),
                ),
            )
    finally:
        conn.close()


def test_d2_a_falha_do_degrau_desfaz_a_evidencia_e_o_reenvio_cura(client, monkeypatch):
    """(D2) A falha na gravacao do DEGRAU do ladder desfaz TUDO (a
    evidencia do reparo, o cursor E o degrau): a tabela `attempts` fica
    VAZIA, o cliente recebe 500 e o REENVIO funciona (a evidencia e o
    degrau sao gravados).

    A atomicidade (regra 17): a evidencia, o cursor e o degrau de uma
    submissao sao consistentes entre si ou nao ha nada gravado.
    """
    import app.errors as errors_mod
    import app.learning as learn

    user = _aluno(client)
    session_id, itens, _ = _abrir_plano(client, user)
    ativo = itens[0]
    item_id = str(ativo["item_id"])
    # O ERRO (a evidencia que habilita o reparo).
    assert _submeter(
        client, session_id, ativo, "errado-xyz", submission_id="s1"
    ).status_code == 200
    antes = len(_tentativas(user["id"]))

    original = errors_mod.persist_ladder_state

    def _falha(*args, **kwargs):
        raise RuntimeError("falha injetada na gravacao do degrau")

    monkeypatch.setattr(errors_mod, "persist_ladder_state", _falha)
    monkeypatch.setattr(learn.errors, "persist_ladder_state", _falha)
    # O TestClient relanca a excecao do servidor por padrao: com
    # `raise_server_exceptions=False` a resposta 500 e observavel.
    with TestClient(app, raise_server_exceptions=False) as cliente_500:
        cliente_500.cookies.update(client.cookies)
        reparo = cliente_500.post(
            "/api/learning/attempts/v2",
            json={
                "session_id": int(session_id),
                "occurrence_id": ativo["occurrence_id"],
                "item_id": item_id,
                "response": _chave_de(item_id),
                "submission_id": "s2",
                "action": "texto",
                "repair": True,
            },
        )
    # So o patch do motor volta ao normal (o `monkeypatch.undo()`
    # desfaz TUDO, inclusive o `DB_PATH`).
    monkeypatch.setattr(errors_mod, "persist_ladder_state", original)
    monkeypatch.setattr(learn.errors, "persist_ladder_state", original)
    # O servidor devolveu 500 (a falha e do servidor, nao do cliente).
    assert reparo.status_code == 500, reparo.text
    # NADA foi commitado: a evidencia do reparo nao existe.
    assert len(_tentativas(user["id"])) == antes
    # O REENVIO (a MESMA `submission_id`) funciona: a evidencia e o
    # degrau sao gravados juntos.
    reenvio = _submeter(
        client,
        session_id,
        ativo,
        _chave_de(item_id),
        submission_id="s2",
        repair=True,
    )
    assert reenvio.status_code == 200, reenvio.text
    assert reenvio.json()["evidence_state"] == "verificada"
    linhas = _tentativas(user["id"])
    assert len(linhas) == antes + 1
    assert linhas[-1]["repair_of"] == linhas[0]["id"]
    # O degrau foi gravado (o reparo valido zera o degrau).
    assert _item_ativo(client)["rung"] == 0
    assert _item_ativo(client)["repair_state"] == "resolvido"


def test_d2_o_replay_cura_o_degrau_faltante(client, monkeypatch):
    """(D2) O REPLAY (P0) CURA o degrau faltante: se uma evidencia de
    REPARO ficou commitada sem o degrau (o estado que a falha antiga
    produzia), o reenvio da MESMA `submission_id` regrava o degrau — o
    `repair_state`/`rung` deixam de ser falsos."""
    user = _aluno(client)
    session_id, itens, _ = _abrir_plano(client, user)
    ativo = itens[0]
    item_id = str(ativo["item_id"])
    assert _submeter(
        client, session_id, ativo, "errado-xyz", submission_id="s1"
    ).status_code == 200
    reparo = _submeter(
        client, session_id, ativo, _chave_de(item_id), submission_id="s2", repair=True
    )
    assert reparo.status_code == 200, reparo.text
    # O estado QUE O DEFEITO PRODUZIA: a evidencia do reparo existe e o
    # degrau NAO.
    conn = db.get_connection()
    try:
        with conn:
            conn.execute("DELETE FROM ladder_state")
    finally:
        conn.close()
    assert _item_ativo(client)["repair_state"] == "resolvido"
    assert _item_ativo(client)["rung"] == 0
    # O REPLAY cura: o degrau volta a ser gravado.
    replay = _submeter(
        client, session_id, ativo, _chave_de(item_id), submission_id="s2", repair=True
    )
    assert replay.status_code == 200, replay.text
    conn = db.get_connection()
    try:
        linha = conn.execute(
            "SELECT rung FROM ladder_state WHERE occurrence_id = ?",
            (ativo["occurrence_id"],),
        ).fetchone()
    finally:
        conn.close()
    assert linha is not None, "o replay nao curou o degrau faltante"
    assert int(linha["rung"]) == 0
    # E nada foi gravado a mais na `attempts` (o replay e idempotente).
    assert len(_tentativas(user["id"])) == 2


def test_d3_o_replay_devolve_o_mesmo_corpo(client):
    """(D3) O replay (P0) devolve o MESMO corpo da primeira resposta: o
    `answer_key` do item FECHADO (o que o runner precisa para o
    feedback), o `unit_status` e o `next_step_id` reais."""
    user = _aluno(client)
    session_id, itens, _ = _abrir_plano(client, user)
    ativo = itens[0]
    original = _submeter(
        client, session_id, ativo, _chave_de(str(ativo["item_id"])), submission_id="s1"
    )
    assert original.status_code == 200, original.text
    corpo_original = original.json()
    replay = _submeter(
        client, session_id, ativo, _chave_de(str(ativo["item_id"])), submission_id="s1"
    )
    assert replay.status_code == 200, replay.text
    corpo_replay = replay.json()
    assert set(corpo_original) == set(corpo_replay)
    # O `answer_key` (o gabarito do item FECHADO) volta no replay.
    assert corpo_replay["answer_key"] == corpo_original["answer_key"]
    assert corpo_replay["answer_key"]
    # O `unit_status` e o `next_step_id` sao os REAIS (nunca `null`).
    assert corpo_replay["unit_status"] == corpo_original["unit_status"]
    assert corpo_replay["unit_status"] is not None
    assert corpo_replay["next_step_id"] == corpo_original["next_step_id"]
    assert corpo_replay["next_step_id"] is not None
    # E o replay nao grava nada novo.
    assert len(_tentativas(user["id"])) == 1


def test_d4_o_option_index_nao_vai_para_o_details_json(client):
    """(D4) O `details_json` NAO carrega o `option_index`: num item
    `multiple_choice` ele e o indice da opcao ESCOLHIDA — quando a
    resposta esta correta, ele e o indice da CHAVE (o gabarito em forma
    numerica)."""
    user = _aluno(client)
    session_id, itens, _ = _abrir_plano(client, user)
    # Um item `multiple_choice` (o `s1`).
    alvo = None
    for item in itens:
        if str(item.get("item_id") or "").endswith("-s1-i1"):
            alvo = item
            break
    assert alvo is not None, itens
    # O item `s1-i1` so fica ATIVO depois dos itens da frente.
    _avancar_ate(client, session_id, itens, alvo)
    resp = _submeter(
        client, session_id, alvo, _chave_de(str(alvo["item_id"])), submission_id="s1"
    )
    assert resp.status_code == 200, resp.text
    detalhes = json.loads(_tentativas(user["id"])[-1]["details_json"])
    assert "option_index" not in detalhes
    # O `score_closed_item` CONTINUA devolvendo o diagnostico (o servidor
    # usa o indice internamente).
    from app import scoring

    item = curriculum.get_item(str(alvo["item_id"]))
    score, detail = scoring.score_closed_item(item, _chave_de(str(alvo["item_id"])))
    assert score == 1.0
    assert "option_index" in detail


def test_d5_a_entrega_vazia_em_item_de_producao_nao_domina_a_unidade(client, monkeypatch):
    """(D5) A entrega VAZIA em item de PRODUCAO LIBRE e recusada (422
    `resposta_vazia`): "producao vazia nao gera credito". Duas
    entregas vazias em dias distintos NAO podem DOMINAR a unidade."""
    import app.learning as learn

    user = _aluno(client)
    session_id, itens, _ = _abrir_plano(client, user)
    livre = None
    for item in itens:
        if item.get("item_kind") == "praticada":
            livre = item
            break
    assert livre is not None, itens
    _avancar_ate(client, session_id, itens, livre)
    # A entrega VAZIA e recusada (nada gravado).
    resp = _submeter(client, session_id, livre, "", submission_id="s1")
    assert resp.status_code == 422, resp.text
    assert resp.json()["detail"]["reason"] == "resposta_vazia"
    assert not [
        linha
        for linha in _tentativas(user["id"])
        if linha["evidence_state"] == "praticada"
    ]
    # A unidade NAO fica `dominada` por causa da entrega vazia.
    T1 = T0 + DIA
    monkeypatch.setattr(learn, "_relogio_do_servidor", lambda: T1)
    assert client.get("/api/learning/units/A1-U1").json()["status"] != "dominada"


def test_d5_a_entrega_vazia_em_item_de_producao_dos_dois_dias_nao_domina(client, monkeypatch):
    """(D5) O roteiro INTEIRO do defeito: duas submissoes com
    `response=""` no `s4` em dias distintos -> a unidade NAO vira
    `dominada` (a `praticada` guiada do `s3` tambem nao conta)."""
    import app.learning as learn

    user = _aluno(client)
    session_id, itens, _ = _abrir_plano(client, user)
    _executar_bateria(client, session_id, itens)
    _executar_s3(client, session_id, itens)
    assert client.post(
        "/api/learning/plan/finish", json={"session_id": int(session_id)}
    ).status_code == 200
    T1 = T0 + DIA
    monkeypatch.setattr(learn, "_relogio_do_servidor", lambda: T1)
    session2, itens2, _ = _abrir_plano(client, user)
    s4 = [i for i in itens2 if str(i.get("step_id") or "").endswith("-s4")]
    assert s4, itens2
    # A entrega VAZIA e recusada (nao ha `praticada` gravada).
    resp = _submeter(client, session2, s4[0], "", submission_id="s4-1")
    assert resp.status_code == 422, resp.text
    assert client.post(
        "/api/learning/plan/finish", json={"session_id": int(session2)}
    ).status_code == 200
    T2 = T1 + DIA
    monkeypatch.setattr(learn, "_relogio_do_servidor", lambda: T2)
    session3, itens3, _ = _abrir_plano(client, user)
    s4b = [i for i in itens3 if str(i.get("step_id") or "").endswith("-s4")]
    assert s4b, itens3
    resp = _submeter(client, session3, s4b[0], "", submission_id="s4-2")
    assert resp.status_code == 422, resp.text
    # A unidade NAO e `dominada` (nao ha DUAS `praticada` do `s4`).
    assert client.get("/api/learning/units/A1-U1").json()["status"] != "dominada"


def test_d7_o_reparo_nao_pode_ser_repetido_depois_de_um_reparo_valido(client):
    """(D7) Depois de um reparo VALIDO, um NOVO `repair: true` e
    recusado (409 `reparo_pendente`) e NADA e gravado: o reparo nao
    encadeia e o `repair_of` continua apontando para a evidencia
    errada ORIGINAL."""
    user = _aluno(client)
    session_id, itens, _ = _abrir_plano(client, user)
    ativo = itens[0]
    item_id = str(ativo["item_id"])
    assert _submeter(
        client, session_id, ativo, "errado-xyz", submission_id="s1"
    ).status_code == 200
    reparo = _submeter(
        client, session_id, ativo, _chave_de(item_id), submission_id="s2", repair=True
    )
    assert reparo.status_code == 200, reparo.text
    assert reparo.json()["evidence_state"] == "verificada"
    assert reparo.json()["score"] == 1.0
    # O item continua ativo e o reparo esta RESOLVIDO.
    assert _item_ativo(client)["repair_state"] == "resolvido"
    # Um NOVO reparo e recusado e nada e gravado.
    antes = len(_tentativas(user["id"]))
    repetido = _submeter(
        client, session_id, ativo, _chave_de(item_id), submission_id="s3", repair=True
    )
    assert repetido.status_code == 409, repetido.text
    assert repetido.json()["detail"]["reason"] == "reparo_pendente"
    assert len(_tentativas(user["id"])) == antes
    # O degrau NAO foi re-zerado nem re-avancado.
    assert _item_ativo(client)["rung"] == 0
    assert _item_ativo(client)["repair_state"] == "resolvido"
    # O `repair_of` do reparo valido aponta para o ERRO ORIGINAL.
    linhas = _tentativas(user["id"])
    assert linhas[1]["repair_of"] == linhas[0]["id"]
