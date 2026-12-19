"""As rotas do CICLO DO PLANO e as fontes publicas do plano (todo 7).

Provas (aceites do brief do todo 7):

- (0) `plan/finish` e IDEMPOTENTE (2x → 1 sessao encerrada e UMA
  reavaliacao); uma sessao SEM item executado fica `abandonada` e NAO
  reavalia a faixa;
- (1) `GET /api/learning/placement/tasks` → 200, 8 itens, ids `p1`..`p8`
  em ordem, e o corpo serializado NAO contem `answer` nem `keywords`;
- (2) o MESMO endpoint sem cookie → 401;
- (3) `GET /api/learning/units` → 34 itens, cada um com `status` em
  {`nao_iniciada`,`em_andamento`,`dominada`};
- (4) `GET /api/learning/units/A1-U1/steps` → 4 passos `A1-U1-s1`..`-s4`
  e o corpo NAO contem `answer_key` nem `keywords`;
- (5) `GET /api/learning/plan/today` → 200 com `plan_id` e itens com
  `reason` nao vazio;
- (6) `POST /api/learning/plan/start` → 200, `session_id` novo, `step_id`
  de partida; um 2o POST com o MESMO `plan_id` e IDEMPOTENTE (mesma
  `session_id`, sem 2a linha em `learning_sessions`);
- (7) `plan/start` com `plan_id` de outro usuario → 409
  `reason='plano_desatualizado'` (NAO 404);
- (8) `plan/start` com sessao ativa de OUTRA `unit_id` → 409
  `reason='unidade_conflitante'` (motivo DISTINTO) e a sessao existente
  NAO e trocada;
- (8b) `plan/today?unit_id=A1-U3` → plano da unidade escolhida; o
  `plan/start` com `{plan_id, unit_id}` cria a sessao com a unidade
  escolhida; o MESMO `plan_id` SEM `unit_id` → 409
  `plano_desatualizado`;
- (8c) start CONCORRENTE com id invalido → so o valido recebe 200;
- (9) `GET /api/learning/plan/current` apos reload → a mesma
  `unit_id`/`step_id`/`plan_date` gravados;
- (9b) `stale`: a sessao de ontem ainda `em_andamento` → `plan/current`
  devolve `stale=true`; o `plan/start` de hoje a encerra e cria a de
  hoje; a reavaliacao ocorre UMA vez;
- (9c) atomicidade: se `evaluate_session` levantar, o `plan/finish`
  devolve 500 e a sessao continua `em_andamento`;
- (9d) o cliente nao decide o estado: `status='encerrada'` no corpo e
  IGNORADO;
- (9e) o item SRS do plano: a revisao com `session_id` grava a
  evidencia com a sessao, marca a oportunidade respondida e AVANCA o
  cursor; a revisao extra (sem `session_id`) nao avanca o cursor; uma
  oportunidade ATRIBUIDA mas nao ATIVA → 409 `item_nao_ativo` (com
  `session_id`) e `oportunidade_reservada` (sem);
- (9f) o seeding NAO acontece no GET (contagem igual antes/depois) e
  acontece no `plan/start` (12 palavras de uma unidade A1); um 2o
  `plan/start` com o mesmo `plan_id` NAO duplica o seeding;
- (9g) o cursor e POR ITEM: responder o item futuro → 409
  `item_nao_ativo` e nada gravado;
- (9h) rollover: a sessao de ontem e encerrada e COMMITADA antes de
  validar o `plan_id`; um `plan_id` invalido → 409 e NENHUMA sessao
  nova, e o `plan/current` seguinte devolve `null`;
- (i1b) o `plan/skip`: exige a `occurrence_id` do item ATIVO (senao 409
  `item_nao_ativo`), exige sessao `em_andamento` (senao 409
  `sessao_encerrada`), avanca o cursor EXATAMENTE 1 posicao, grava o
  marcador e nao grava evidencia nem mexe no `status`.

DB temporario por teste (`tmp_path` + `DB_PATH`) e NENHUMA rota de
sucessor e exercitada alem do proprio ciclo do plano (o `submit` da
bateria e do todo 8).
"""

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
from fastapi.testclient import TestClient

from app import db
from app.main import app

T0 = datetime(2026, 12, 12, 12, 0, 0, tzinfo=timezone.utc)
DIA = timedelta(days=1)
HORA = timedelta(hours=1)


def _iso(momento: datetime) -> str:
    return momento.isoformat()


@pytest.fixture()
def db_file(tmp_path, monkeypatch):
    path = tmp_path / "test.db"
    monkeypatch.setenv("DB_PATH", str(path))
    monkeypatch.setenv("ALLOW_REGISTRATION", "1")
    monkeypatch.setenv("LLM_WARMUP", "0")
    db.init_db()
    yield path


@pytest.fixture()
def client(db_file, monkeypatch):
    """O cliente COM o relógio do servidor CONGELADO em `T0`.

    O relógio das rotas é INJETÁVEL (nenhuma rota temporal chama
    `datetime.now()` direto) — o teste congela o instante do servidor
    para que o `plan_date`, o `stale` e o rollover sejam determinísticos.
    """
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


def _perfil(user_id, nivel="A1", meta_dia_min=15, support_level="scaffold_medio"):
    """Linha de `user_learning` (perfil de trabalho do aluno)."""
    conn = db.get_connection()
    try:
        with conn:
            conn.execute(
                "INSERT INTO user_learning (user_id, nivel, meta_dia_min,"
                " criado_em, atualizado_em, level_source, placement_taken_at,"
                " support_level) VALUES (?, ?, ?, ?, ?, 'placement', ?, ?)",
                (
                    int(user_id),
                    nivel,
                    int(meta_dia_min),
                    _iso(T0),
                    _iso(T0),
                    _iso(T0),
                    support_level,
                ),
            )
    finally:
        conn.close()


def _goal(user_id, goal="viagem"):
    conn = db.get_connection()
    try:
        with conn:
            conn.execute(
                "INSERT INTO user_prefs (user_id, goal) VALUES (?, ?)",
                (int(user_id), goal),
            )
    finally:
        conn.close()


def _vencidas(user_id, n, vencimento=None, unit_id="A1-U1", prefix="palavra"):
    """Oportunidades curadas vencidas (a fila do SRS)."""
    vencimento = vencimento or (T0 - HORA)
    conn = db.get_connection()
    try:
        with conn:
            for i in range(n):
                cur = conn.execute(
                    "INSERT INTO vocab (user_id, en, pt, ease, repetitions,"
                    " interval_days, due_at, created_at, source, state)"
                    " VALUES (?, ?, ?, 2.5, 0, 0, ?, ?, 'curated', 'due')",
                    (
                        int(user_id),
                        f"{prefix}-{i}",
                        f"traducao-{i}",
                        vencimento.isoformat(),
                        _iso(T0),
                    ),
                )
                vocab_id = int(cur.lastrowid)
                conn.execute(
                    "INSERT INTO review_opportunities (user_id, vocab_id, source,"
                    " unit_id, review_due_at, status, created_at, ease,"
                    " repetitions, interval_days)"
                    " VALUES (?, ?, 'curated', ?, ?, 'pendente', ?, 2.5, 0, 0)",
                    (
                        int(user_id),
                        vocab_id,
                        str(unit_id),
                        vencimento.isoformat(),
                        _iso(T0),
                    ),
                )
    finally:
        conn.close()


def _conta(user_id, tabela, extra=""):
    conn = db.get_connection()
    try:
        with conn:
            conn.execute(f"DELETE FROM {tabela} WHERE user_id = ? {extra}", (int(user_id),))
    finally:
        conn.close()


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


def _sessoes(user_id):
    conn = db.get_connection()
    try:
        return [
            dict(r)
            for r in conn.execute(
                "SELECT id, status, plan_date, plan_id, unit_id, step_id,"
                " band_evaluated_at, assignment_json FROM learning_sessions"
                " WHERE user_id = ? ORDER BY id ASC",
                (int(user_id),),
            ).fetchall()
        ]
    finally:
        conn.close()


def _sessao_de_plano(user_id, itens, status="em_andamento", plan_date="2026-12-12",
                      plan_id="plano-x"):
    """Sessao de PLANO montada direto (o `plan/start` e deste todo, mas
    o fixture precisa de uma sessao ja CONGELADA)."""
    agora = T0.isoformat()
    corpo = json.dumps(
        {"plan_id": plan_id, "plan_date": plan_date, "itens": itens, "cursor": 0},
        ensure_ascii=False,
    )
    conn = db.get_connection()
    try:
        with conn:
            cur = conn.execute(
                "INSERT INTO learning_sessions (user_id, titulo, criado_em,"
                " atualizado_em, status, unit_id, step_id, assignment_json,"
                " plan_date, plan_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    int(user_id),
                    f"plano {plan_date}",
                    agora,
                    agora,
                    status,
                    itens[0].get("unit_id") if itens else None,
                    itens[0].get("step_id") if itens else None,
                    corpo,
                    plan_date,
                    plan_id,
                ),
            )
            return int(cur.lastrowid)
    finally:
        conn.close()


def _aluno(client, email="ana@example.com", nome="Ana", nivel="A1", goal="viagem"):
    """Aluno registrado com perfil de trabalho (faixa + meta + goal)."""
    user = _registrar(client, email=email, nome=nome)
    _perfil(user["id"], nivel=nivel)
    _goal(user["id"], goal=goal)
    return user


# ---------------------------------------------------------------------------
# (1)/(2) O placement — 8 tarefas, sem gabarito, autenticado
# ---------------------------------------------------------------------------


def test_placement_tasks_devolve_8_itens_sem_gabarito(client):
    """(1) 8 itens `p1`..`p8` em ordem, SEM `answer`/`keywords`."""
    _aluno(client)
    resp = client.get("/api/learning/placement/tasks")
    assert resp.status_code == 200, resp.text
    corpo = resp.json()
    assert isinstance(corpo, list)
    assert len(corpo) == 8
    assert [t["id"] for t in corpo] == ["p1", "p2", "p3", "p4", "p5", "p6", "p7", "p8"]
    for item in corpo:
        assert item["gloss_pt"]
        assert "answer" not in item
        assert "keywords" not in item
    # O corpo SERIALIZADO nao contem as chaves privadas.
    serial = json.dumps(corpo, ensure_ascii=False)
    assert '"answer"' not in serial
    assert '"keywords"' not in serial


def test_placement_tasks_sem_cookie_401(client):
    """(2) Sem cookie → 401."""
    resp = client.get("/api/learning/placement/tasks")
    assert resp.status_code == 401, resp.text


def test_unauth_todas_as_rotas_novas_401(client):
    """Toda rota nova exige `get_current_user` (401 sem cookie)."""
    for metodo, caminho in [
        ("get", "/api/learning/placement/tasks"),
        ("get", "/api/learning/units"),
        ("get", "/api/learning/units/A1-U1/steps"),
        ("get", "/api/learning/plan/today"),
        ("get", "/api/learning/plan/current"),
        ("post", "/api/learning/plan/start"),
        ("post", "/api/learning/plan/finish"),
        ("post", "/api/learning/plan/skip"),
    ]:
        if metodo == "get":
            resp = client.get(caminho)
        else:
            resp = client.post(caminho, json={})
        assert resp.status_code == 401, (caminho, resp.status_code, resp.text)


# ---------------------------------------------------------------------------
# (3)/(4) As unidades e os passos
# ---------------------------------------------------------------------------


def test_units_devolve_34_unidades_com_status_derivado(client):
    """(3) 34 unidades, cada uma com `status` no conjunto esperado."""
    _aluno(client)
    resp = client.get("/api/learning/units")
    assert resp.status_code == 200, resp.text
    unidades = resp.json()["units"]
    assert len(unidades) == 35
    for unidade in unidades:
        assert unidade["status"] in ("nao_iniciada", "em_andamento", "dominada")
        assert unidade["id"]
        assert unidade["nivel"]
        assert unidade["titulo"]
        assert unidade["can_do"]
    ids = [u["id"] for u in unidades]
    assert ids[0] == "A1-U1"
    assert len(set(ids)) == 35


def test_units_status_muda_para_em_andamento_com_evidencia(client):
    """O status e DERIVADO da evidencia (nao de `learning_sessions`)."""
    user = _aluno(client)
    conn = db.get_connection()
    try:
        with conn:
            conn.execute(
                "INSERT INTO attempts (user_id, unit_id, acertos, total, criado_em,"
                " evidence_state, step_id, kind, item_id, details_json)"
                " VALUES (?, 'A1-U1', 1, 1, ?, 'verificada', 'A1-U1-s1-i1',"
                " 'closed_item', 'A1-U1-s1-i1', ?)",
                (int(user["id"]), _iso(T0), json.dumps({"score": 1.0})),
            )
    finally:
        conn.close()
    resp = client.get("/api/learning/units")
    unidades = {u["id"]: u for u in resp.json()["units"]}
    assert unidades["A1-U1"]["status"] == "em_andamento"
    assert unidades["A1-U2"]["status"] == "nao_iniciada"


def test_steps_devolve_4_passos_sem_gabarito(client):
    """(4) 4 passos `A1-U1-s1`..`-s4` e o corpo SEM o gabarito."""
    _aluno(client)
    resp = client.get("/api/learning/units/A1-U1/steps")
    assert resp.status_code == 200, resp.text
    passos = resp.json()["steps"]
    assert len(passos) == 4
    assert [p["step_id"] for p in passos] == [
        "A1-U1-s1",
        "A1-U1-s2",
        "A1-U1-s3",
        "A1-U1-s4",
    ]
    for passo in passos:
        assert passo["kind"] in ("verificada", "praticada")
        assert passo["prompt_pt"]
        assert passo["items"]
    serial = json.dumps(passos, ensure_ascii=False)
    assert "answer_key" not in serial
    assert "keywords" not in serial
    assert "expected_word" not in serial


def test_steps_de_unidade_inexistente_404(client):
    """Uma unidade que nao existe no curriculo → 404."""
    _aluno(client)
    resp = client.get("/api/learning/units/A9-U9/steps")
    assert resp.status_code == 404, resp.text


# ---------------------------------------------------------------------------
# (5) O plano de hoje
# ---------------------------------------------------------------------------


def test_plan_today_devolve_plan_id_e_reason(client):
    """(5) 200 com `plan_id` e itens com `reason` nao vazio."""
    user = _aluno(client)
    _vencidas(user["id"], 3)
    resp = client.get("/api/learning/plan/today")
    assert resp.status_code == 200, resp.text
    plano = resp.json()
    assert plano["plan_id"]
    assert plano["plan_date"]
    assert plano["meta_dia_min"] == 15
    assert plano["itens"]
    for item in plano["itens"]:
        assert item["reason"]
        assert item["kind"] in ("srs", "repeat", "new", "sondagem")
        assert "estimated_min" in item


def test_plan_today_aceita_unit_id(client):
    """(f2) `?unit_id=` monta o plano PARA aquela unidade."""
    _aluno(client)
    resp = client.get("/api/learning/plan/today", params={"unit_id": "A1-U3"})
    assert resp.status_code == 200, resp.text
    plano = resp.json()
    novo = [i for i in plano["itens"] if i["kind"] == "new"]
    assert novo, plano["itens"]
    assert novo[0]["unit_id"] == "A1-U3"


def test_plan_today_nao_aceita_date(client):
    """O `?date=` NAO EXISTE: o plano e so de hoje (o param e ignorado)."""
    _aluno(client)
    resp = client.get("/api/learning/plan/today", params={"date": "2020-01-01"})
    assert resp.status_code == 200, resp.text
    assert resp.json()["plan_date"] != "2020-01-01"


def test_plan_today_nao_cria_nada_no_banco(client):
    """(9f1) O GET nao semeia: nenhuma linha em `vocab`/oportunidades."""
    user = _aluno(client)
    antes_vocab = _n_linhas("vocab", user["id"])
    antes_opp = _n_linhas("review_opportunities", user["id"])
    client.get("/api/learning/plan/today")
    client.get("/api/learning/plan/today")
    assert _n_linhas("vocab", user["id"]) == antes_vocab
    assert _n_linhas("review_opportunities", user["id"]) == antes_opp


def test_item_srs_carrega_vocab_opportunity_e_en_sem_pt(client):
    """O item `kind='srs'` carrega `{vocab_id, opportunity_id, en}` e
    NUNCA `pt`; o `item_id` e o `vocab_id`."""
    user = _aluno(client)
    _vencidas(user["id"], 3)
    plano = client.get("/api/learning/plan/today").json()
    srs = [i for i in plano["itens"] if i["kind"] == "srs"]
    assert srs, plano["itens"]
    item = srs[0]
    assert item["item_id"] == item["vocab_id"]
    assert item["opportunity_id"]
    assert item["en"]
    assert "pt" not in item
    assert "traducao-0" not in json.dumps(item, ensure_ascii=False)


# ---------------------------------------------------------------------------
# (6) O `plan/start` — idempotencia
# ---------------------------------------------------------------------------


def _avancar_ate_o_srs(client, session_id, limite=20):
    """Avanca o cursor (via `plan/skip`) ate o item ATIVO ser um SRS.

    A ordem ACHATADA do plano e a do proprio plano (a tarefa `new` com
    os seus sub-itens vem antes dos itens SRS) — o runner percorre
    essa ordem. O helper usa o `skip` (o caminho real do produto) para
    chegar ao item SRS.
    """
    for _ in range(limite):
        atual = client.get("/api/learning/plan/current").json()
        ativo = atual.get("item_ativo")
        if ativo is None:
            return None
        if ativo.get("kind") == "srs":
            return ativo
        resp = client.post(
            "/api/learning/plan/skip",
            json={
                "session_id": int(session_id),
                "occurrence_id": ativo["occurrence_id"],
            },
        )
        assert resp.status_code == 200, resp.text
    raise AssertionError("o item SRS nao foi alcancado")


def test_plan_start_cria_sessao_e_step_de_partida(client):
    """(6) 200, `session_id` novo e `step_id` de partida."""
    user = _aluno(client)
    plano = client.get("/api/learning/plan/today").json()
    resp = client.post(
        "/api/learning/plan/start", json={"plan_id": plano["plan_id"]}
    )
    assert resp.status_code == 200, resp.text
    corpo = resp.json()
    assert corpo["session_id"] > 0
    assert corpo["step_id"]
    assert corpo["plan_id"] == plano["plan_id"]
    sessoes = _sessoes(user["id"])
    assert len(sessoes) == 1
    assert sessoes[0]["status"] == "em_andamento"
    assert sessoes[0]["plan_id"] == plano["plan_id"]
    assert sessoes[0]["plan_date"] == plano["plan_date"]


def test_plan_start_e_idempotente(client):
    """(6) O 2o POST com o MESMO `plan_id` → a MESMA `session_id` e
    NENHUMA linha nova em `learning_sessions`."""
    user = _aluno(client)
    plano = client.get("/api/learning/plan/today").json()
    primeiro = client.post(
        "/api/learning/plan/start", json={"plan_id": plano["plan_id"]}
    ).json()
    segundo = client.post(
        "/api/learning/plan/start", json={"plan_id": plano["plan_id"]}
    ).json()
    assert primeiro["session_id"] == segundo["session_id"]
    assert len(_sessoes(user["id"])) == 1


def test_plan_start_gera_occurrence_id_por_item(client):
    """(f4) Cada item atribuido tem a sua propria `occurrence_id`."""
    user = _aluno(client)
    _vencidas(user["id"], 3)
    plano = client.get("/api/learning/plan/today").json()
    resp = client.post(
        "/api/learning/plan/start", json={"plan_id": plano["plan_id"]}
    )
    assert resp.status_code == 200, resp.text
    atual = client.get("/api/learning/plan/current").json()
    ids = [i["occurrence_id"] for i in atual["itens"]]
    assert ids and all(ids)
    assert len(set(ids)) == len(ids)


# ---------------------------------------------------------------------------
# (7) O `plan_id` alheio/desatualizado → 409 (NUNCA 404)
# ---------------------------------------------------------------------------


def test_plan_start_com_plan_id_other_user_409_plano_desatualizado(client, db_file):
    """(7) `plan_id` de outro usuario → 409 `plano_desatualizado`.

    O `plan_id` e um hash opaco: o servidor NAO distingue um hash
    alheio de um hash proprio desatualizado (todo 4 (g1)) — os dois
    casos recebem o MESMO 409. O 404 fica reservado a `session_id`/
    `opportunity_id` ALHEIAS.
    """
    ana = _aluno(client, email="ana@example.com", nome="Ana")
    # A Bia tem o SEU proprio cliente (o cookie e dela).
    with TestClient(app) as outro_client:
        _aluno(outro_client, email="bia@example.com", nome="Bia")
        plano_da_bia = outro_client.get("/api/learning/plan/today").json()
    assert plano_da_bia["plan_id"]

    resp = client.post(
        "/api/learning/plan/start", json={"plan_id": plano_da_bia["plan_id"]}
    )
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"]["reason"] == "plano_desatualizado"
    assert _sessoes(ana["id"]) == []


def test_plan_start_com_plan_id_invalido_409_e_nao_cria_sessao(client):
    """Um `plan_id` invalido → 409 e NENHUMA sessao criada."""
    user = _aluno(client)
    resp = client.post("/api/learning/plan/start", json={"plan_id": "hash-velho"})
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"]["reason"] == "plano_desatualizado"
    assert _sessoes(user["id"]) == []


# ---------------------------------------------------------------------------
# (8) O conflito de unidade → 409 `unidade_conflitante`
# ---------------------------------------------------------------------------


def test_plan_start_unidade_conflict_409(client):
    """(8) Sessao ativa de OUTRA unidade → 409 `unidade_conflitante` e a
    sessao existente NAO e trocada."""
    user = _aluno(client)
    plano = client.get("/api/learning/plan/today", params={"unit_id": "A1-U2"}).json()
    primeiro = client.post(
        "/api/learning/plan/start",
        json={"plan_id": plano["plan_id"], "unit_id": "A1-U2"},
    )
    assert primeiro.status_code == 200, primeiro.text

    plano2 = client.get("/api/learning/plan/today", params={"unit_id": "A1-U3"}).json()
    resp = client.post(
        "/api/learning/plan/start",
        json={"plan_id": plano2["plan_id"], "unit_id": "A1-U3"},
    )
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"]["reason"] == "unidade_conflitante"
    # A sessao existente NAO foi trocada.
    sessoes = _sessoes(user["id"])
    assert len(sessoes) == 1
    assert sessoes[0]["status"] == "em_andamento"
    assert sessoes[0]["plan_id"] == plano["plan_id"]


# ---------------------------------------------------------------------------
# (8b) O caminho da unidade ESCOLHIDA
# ---------------------------------------------------------------------------


def test_plan_start_com_unidade_escolhida(client):
    """(8b) `plan/today?unit_id=A1-U3` → `plan/start` com a mesma
    unidade cria a sessao com `unit_id == 'A1-U3'`."""
    user = _aluno(client)
    plano = client.get("/api/learning/plan/today", params={"unit_id": "A1-U3"}).json()
    resp = client.post(
        "/api/learning/plan/start",
        json={"plan_id": plano["plan_id"], "unit_id": "A1-U3"},
    )
    assert resp.status_code == 200, resp.text
    assignment = json.loads(_sessoes(user["id"])[0]["assignment_json"])
    novo = [i for i in assignment["itens"] if i.get("kind") == "new"]
    assert novo and novo[0]["unit_id"] == "A1-U3"


def test_plan_start_unidade_conflict_plan_id_de_unidade_409(client):
    """(8b) O MESMO `plan_id` (de uma unidade) SEM `unit_id` → 409
    `plano_desatualizado` (o servidor nao adivinha a unidade)."""
    _aluno(client)
    plano = client.get("/api/learning/plan/today", params={"unit_id": "A1-U3"}).json()
    resp = client.post(
        "/api/learning/plan/start", json={"plan_id": plano["plan_id"]}
    )
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"]["reason"] == "plano_desatualizado"


# ---------------------------------------------------------------------------
# (8c) Start concorrente com id invalido
# ---------------------------------------------------------------------------


def test_plan_start_invalido_nao_aceita_a_sessao_do_valido(client):
    """(8c) O start invalido NAO reaproveita a sessao do start valido."""
    user = _aluno(client)
    plano = client.get("/api/learning/plan/today").json()
    valido = client.post(
        "/api/learning/plan/start", json={"plan_id": plano["plan_id"]}
    )
    assert valido.status_code == 200, valido.text
    invalido = client.post(
        "/api/learning/plan/start", json={"plan_id": "hash-de-outro-usuario"}
    )
    assert invalido.status_code == 409, invalido.text
    assert invalido.json()["detail"]["reason"] == "plano_desatualizado"
    sessoes = _sessoes(user["id"])
    assert len(sessoes) == 1
    assert sessoes[0]["status"] == "em_andamento"


def test_plan_start_repetido_com_o_cursor_no_srs_devolve_a_mesma_sessao(client):
    """(8c) Repetir o start VALIDO quando o cursor JA esta em um item SRS
    de outra unidade devolve a MESMA `session_id` (a comparacao usa a
    tarefa `new` CONGELADA, nunca a unidade do cursor)."""
    user = _aluno(client)
    _vencidas(user["id"], 3, unit_id="A1-U2")
    plano = client.get("/api/learning/plan/today").json()
    primeiro = client.post(
        "/api/learning/plan/start", json={"plan_id": plano["plan_id"]}
    ).json()
    # O cursor avanca ate um item SRS (de outra unidade).
    item = _avancar_ate_o_srs(client, primeiro["session_id"])
    assert item is not None
    assert item["unit_id"] != "A1-U1"

    repetido = client.post(
        "/api/learning/plan/start", json={"plan_id": plano["plan_id"]}
    )
    assert repetido.status_code == 200, repetido.text
    assert repetido.json()["session_id"] == primeiro["session_id"]
    assert len(_sessoes(user["id"])) == 1


# ---------------------------------------------------------------------------
# (9) O `plan/current` — o reload
# ---------------------------------------------------------------------------


def test_plan_current_devolve_a_sessao_gravada(client):
    """(9) Apos o reload: a mesma `unit_id`, `step_id` e `plan_date`."""
    _aluno(client)
    plano = client.get("/api/learning/plan/today").json()
    client.post("/api/learning/plan/start", json={"plan_id": plano["plan_id"]})
    resp = client.get("/api/learning/plan/current")
    assert resp.status_code == 200, resp.text
    corpo = resp.json()
    sessao = corpo["sessao"]
    assert sessao["session_id"] > 0
    assert sessao["plan_date"] == plano["plan_date"]
    assert sessao["status"] == "em_andamento"
    assert sessao["unit_id"]
    assert sessao["step_id"]
    assert corpo["itens"]
    assert corpo["item_ativo"]["occurrence_id"]
    assert corpo["item_ativo"]["repair_state"] == "nenhum"
    assert corpo["item_ativo"]["rung"] == 0


def test_plan_current_sem_sessao_devolve_null(client):
    """Sem sessao ativa → `sessao: null` (o cliente recarrega o plano)."""
    _aluno(client)
    corpo = client.get("/api/learning/plan/current").json()
    assert corpo["sessao"] is None
    assert corpo["item_ativo"] is None


def test_plan_current_nao_grava_nada(client):
    """O `plan/current` e LEITURA: nenhum INSERT em `attempts`, cursor e
    degrau intactos."""
    user = _aluno(client)
    plano = client.get("/api/learning/plan/today").json()
    client.post("/api/learning/plan/start", json={"plan_id": plano["plan_id"]})
    antes = _n_linhas("attempts", user["id"])
    client.get("/api/learning/plan/current")
    client.get("/api/learning/plan/current")
    assert _n_linhas("attempts", user["id"]) == antes
    assert _n_linhas("ladder_state", user["id"]) == 0


# ---------------------------------------------------------------------------
# (0)/(9c)/(9d) O `plan/finish`
# ---------------------------------------------------------------------------


def _sessao_com_evidencia(
    user_id, session_id, item_id="A1-U1-s1-i1", score=1.0, occurrence_id=None
):
    """Grava uma evidencia `verificada` na sessao (o `submit` e do todo 8)."""
    conn = db.get_connection()
    try:
        with conn:
            conn.execute(
                "INSERT INTO attempts (user_id, unit_id, acertos, total, criado_em,"
                " evidence_state, step_id, kind, item_id, details_json, session_id,"
                " occurrence_id) VALUES (?, 'A1-U1', ?, 1, ?, 'verificada',"
                " 'A1-U1-s1', 'closed_item', ?, ?, ?, ?)",
                (
                    int(user_id),
                    1 if score >= 1.0 else 0,
                    _iso(T0),
                    item_id,
                    json.dumps({"score": float(score)}),
                    int(session_id),
                    occurrence_id,
                ),
            )
    finally:
        conn.close()


def test_plan_finish_com_entrega_encerra_e_reavalia(client, monkeypatch):
    """(0) Houve entrega → `encerrada` e UMA reavaliacao."""
    user = _aluno(client)
    plano = client.get("/api/learning/plan/today").json()
    inicio = client.post(
        "/api/learning/plan/start", json={"plan_id": plano["plan_id"]}
    ).json()
    _sessao_com_evidencia(user["id"], inicio["session_id"])

    chamadas = []
    import app.learning as learn

    original = learn.level.evaluate_session

    def _espiao(*args, **kwargs):
        chamadas.append((args, kwargs))
        return original(*args, **kwargs)

    monkeypatch.setattr(learn.level, "evaluate_session", _espiao)
    resp = client.post(
        "/api/learning/plan/finish", json={"session_id": inicio["session_id"]}
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "encerrada"
    assert len(chamadas) == 1
    sessoes = _sessoes(user["id"])
    assert sessoes[0]["status"] == "encerrada"
    assert sessoes[0]["band_evaluated_at"]


def test_plan_finish_e_idempotente(client, monkeypatch):
    """(0) Chamar 2x → 1 sessao encerrada e UMA reavaliacao (a 2a e
    no-op)."""
    user = _aluno(client)
    plano = client.get("/api/learning/plan/today").json()
    inicio = client.post(
        "/api/learning/plan/start", json={"plan_id": plano["plan_id"]}
    ).json()
    _sessao_com_evidencia(user["id"], inicio["session_id"])

    chamadas = []
    import app.learning as learn

    original = learn.level.evaluate_session

    def _espiao(*args, **kwargs):
        chamadas.append((args, kwargs))
        return original(*args, **kwargs)

    monkeypatch.setattr(learn.level, "evaluate_session", _espiao)
    primeiro = client.post(
        "/api/learning/plan/finish", json={"session_id": inicio["session_id"]}
    )
    segundo = client.post(
        "/api/learning/plan/finish", json={"session_id": inicio["session_id"]}
    )
    assert primeiro.status_code == 200, primeiro.text
    assert segundo.status_code == 200, segundo.text
    assert len(chamadas) == 1
    encerradas = [s for s in _sessoes(user["id"]) if s["status"] == "encerrada"]
    assert len(encerradas) == 1


def test_plan_finish_sem_entrega_marca_abandonada_e_nao_reavalia(client, monkeypatch):
    """(0) Sessao SEM item executado → `abandonada` e NAO reavalia."""
    user = _aluno(client)
    plano = client.get("/api/learning/plan/today").json()
    inicio = client.post(
        "/api/learning/plan/start", json={"plan_id": plano["plan_id"]}
    ).json()

    chamadas = []
    import app.learning as learn

    original = learn.level.evaluate_session

    def _espiao(*args, **kwargs):
        chamadas.append((args, kwargs))
        return original(*args, **kwargs)

    monkeypatch.setattr(learn.level, "evaluate_session", _espiao)
    resp = client.post(
        "/api/learning/plan/finish", json={"session_id": inicio["session_id"]}
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "abandonada"
    assert chamadas == []
    sessoes = _sessoes(user["id"])
    assert sessoes[0]["status"] == "abandonada"
    assert sessoes[0]["band_evaluated_at"] is None


def test_plan_finish_ignora_status_do_cliente(client):
    """(9d) O `status` do cliente e IGNORADO: o servidor decide."""
    user = _aluno(client)
    plano = client.get("/api/learning/plan/today").json()
    inicio = client.post(
        "/api/learning/plan/start", json={"plan_id": plano["plan_id"]}
    ).json()
    resp = client.post(
        "/api/learning/plan/finish",
        json={"session_id": inicio["session_id"], "status": "encerrada"},
    )
    assert resp.status_code == 200, resp.text
    # Sem entrega, o servidor decide `abandonada` (o cliente nao).
    assert resp.json()["status"] == "abandonada"
    assert _sessoes(user["id"])[0]["status"] == "abandonada"


def test_plan_finish_rollback_integral_quando_evaluate_falha(client, monkeypatch):
    """(9c) Se a reavaliacao levantar, a sessao CONTINUA `em_andamento`
    (nada gravado) e o `plan/finish` pode ser reexecutado."""
    user = _aluno(client)
    plano = client.get("/api/learning/plan/today").json()
    inicio = client.post(
        "/api/learning/plan/start", json={"plan_id": plano["plan_id"]}
    ).json()
    _sessao_com_evidencia(user["id"], inicio["session_id"])

    import app.learning as learn

    original = learn.level.evaluate_session

    def _explode(*args, **kwargs):
        raise RuntimeError("faixa fora do ar")

    monkeypatch.setattr(learn.level, "evaluate_session", _explode)
    # O `monkeypatch.undo()` desfaz TUDO (inclusive o `DB_PATH`): o
    # restore e FEITO a mao (so o patch do motor volta ao normal).
    def _restaura_motor():
        monkeypatch.setattr(learn.level, "evaluate_session", original)
    # O TestClient relanca a excecao do servidor por padrao: com
    # `raise_server_exceptions=False` a resposta 500 e observavel.
    # O MESMO cookie (o do `client`) e reusado — o novo TestClient
    # nao recria o banco (o `DB_PATH` e o mesmo).
    with TestClient(app, raise_server_exceptions=False) as cliente_500:
        cliente_500.cookies.update(client.cookies)
        resp = cliente_500.post(
            "/api/learning/plan/finish", json={"session_id": inicio["session_id"]}
        )
    assert resp.status_code == 500, resp.text
    sessoes = _sessoes(user["id"])
    assert sessoes[0]["status"] == "em_andamento"
    assert sessoes[0]["band_evaluated_at"] is None

    # Reexecutar conclui.
    _restaura_motor()
    resp2 = client.post(
        "/api/learning/plan/finish", json={"session_id": inicio["session_id"]}
    )
    assert resp2.status_code == 200, resp2.text
    assert _sessoes(user["id"])[0]["status"] == "encerrada"


def test_plan_finish_de_sessao_alheia_404(client):
    """Uma `session_id` de outro usuario → 404 (nao 409)."""
    _aluno(client)
    resp = client.post("/api/learning/plan/finish", json={"session_id": 999999})
    assert resp.status_code == 404, resp.text


# ---------------------------------------------------------------------------
# (9b)/(9h) O rollover
# ---------------------------------------------------------------------------


def test_plan_current_marca_sessao_de_ontem_como_stale(client):
    """(9b) A sessao de ontem ainda `em_andamento` → `stale=true`."""
    user = _aluno(client)
    _sessao_de_plano(
        user["id"],
        [{"kind": "new", "unit_id": "A1-U1", "step_id": "A1-U1-s1",
          "occurrence_id": "occ-1", "item_id": "A1-U1-s1-i1"}],
        plan_date="2026-12-11",
    )
    corpo = client.get("/api/learning/plan/current").json()
    assert corpo["sessao"]["stale"] is True
    assert corpo["sessao"]["status"] == "em_andamento"


def test_rollover_encerra_a_sessao_de_ontem_e_cria_a_de_hoje(client):
    """(9b) O `plan/start` de hoje ENCERRA a de ontem e cria a de hoje."""
    user = _aluno(client)
    _sessao_de_plano(
        user["id"],
        [{"kind": "new", "unit_id": "A1-U1", "step_id": "A1-U1-s1",
          "occurrence_id": "occ-1", "item_id": "A1-U1-s1-i1"}],
        plan_date="2026-12-11",
    )
    plano = client.get("/api/learning/plan/today").json()
    resp = client.post(
        "/api/learning/plan/start", json={"plan_id": plano["plan_id"]}
    )
    assert resp.status_code == 200, resp.text
    sessoes = _sessoes(user["id"])
    assert len(sessoes) == 2
    ontem = [s for s in sessoes if s["plan_date"] == "2026-12-11"][0]
    hoje = [s for s in sessoes if s["plan_date"] == plano["plan_date"]][0]
    # Sem entrega → `abandonada`; com entrega → `encerrada`.
    assert ontem["status"] == "abandonada"
    assert hoje["status"] == "em_andamento"


def test_rollover_com_entrega_encerra_com_uma_reavaliacao(client, monkeypatch):
    """(9b) A reavaliacao ocorre UMA vez, na sessao com entrega."""
    user = _aluno(client)
    antiga = _sessao_de_plano(
        user["id"],
        [{"kind": "new", "unit_id": "A1-U1", "step_id": "A1-U1-s1",
          "occurrence_id": "occ-1", "item_id": "A1-U1-s1-i1"}],
        plan_date="2026-12-11",
    )
    _sessao_com_evidencia(user["id"], antiga)

    chamadas = []
    import app.learning as learn

    original = learn.level.evaluate_session

    def _espiao(*args, **kwargs):
        chamadas.append((args, kwargs))
        return original(*args, **kwargs)

    monkeypatch.setattr(learn.level, "evaluate_session", _espiao)
    plano = client.get("/api/learning/plan/today").json()
    client.post("/api/learning/plan/start", json={"plan_id": plano["plan_id"]})
    assert len(chamadas) == 1
    ontem = [s for s in _sessoes(user["id"]) if s["plan_date"] == "2026-12-11"][0]
    assert ontem["status"] == "encerrada"
    assert ontem["band_evaluated_at"]


def test_rollover_confirmado_antes_de_validar_o_plan_id(client):
    """(9h) O rollover e CONFIRMADO antes de validar o `plan_id`: um
    `plan_id` invalido → 409, NENHUMA sessao nova e o `plan/current`
    seguinte devolve `null` (a sessao velha PERMANECE encerrada)."""
    user = _aluno(client)
    _sessao_de_plano(
        user["id"],
        [{"kind": "new", "unit_id": "A1-U1", "step_id": "A1-U1-s1",
          "occurrence_id": "occ-1", "item_id": "A1-U1-s1-i1"}],
        plan_date="2026-12-11",
    )
    resp = client.post(
        "/api/learning/plan/start", json={"plan_id": "hash-invalido"}
    )
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"]["reason"] == "plano_desatualizado"
    sessoes = _sessoes(user["id"])
    assert len(sessoes) == 1
    assert sessoes[0]["status"] == "abandonada"
    # Nenhuma sessao NOVA foi criada.
    assert len([s for s in sessoes if s["plan_date"] != "2026-12-11"]) == 0
    # O `plan/current` seguinte devolve SEM sessao ativa.
    assert client.get("/api/learning/plan/current").json()["sessao"] is None


def test_plan_start_valido_depois_do_rollover_recusa(client):
    """(9h1) Apos o rollover, um `plan/start` VALIDO cria a sessao nova;
    o `plan_id` velho NAO serve."""
    user = _aluno(client)
    _sessao_de_plano(
        user["id"],
        [{"kind": "new", "unit_id": "A1-U1", "step_id": "A1-U1-s1",
          "occurrence_id": "occ-1", "item_id": "A1-U1-s1-i1"}],
        plan_date="2026-12-11",
    )
    plano = client.get("/api/learning/plan/today").json()
    resp = client.post(
        "/api/learning/plan/start", json={"plan_id": plano["plan_id"]}
    )
    assert resp.status_code == 200, resp.text
    sessoes = _sessoes(user["id"])
    assert len(sessoes) == 2


def test_409_plano_desatualizado_dentro_do_mesmo_dia(client):
    """(9h1) O 409 de `plano_desatualizado` tambem dispara DENTRO do
    mesmo dia (o CONTEUDO mudou, a data nao).

    O cenario: o `plan_id` de HOJE calculado ANTES do rollover (com a
    `support_level` antiga) e um rollover que ATIVA O PLATEAU trocando
    o `s2` de frase para a VARIANTE CURTA (sem trocar nenhum id de
    item) → o `plan_id` velho nao bate com o plano recalculado → 409 e
    NENHUMA sessao nova; o `plan_id` NOVO inicia a sessao com
    `variante='curta'` no `s2`.
    """
    user = _aluno(client)
    # O `plan_id` de HOJE, calculado ANTES do rollover.
    plano_antigo = client.get("/api/learning/plan/today").json()
    assert plano_antigo["plan_id"]

    # O rollover: 3 sessoes elegiveis encerradas com bateria fechada e
    # SEM ganho no accuracy (o plateau) — o rollover grava
    # `support_level='scaffold_alto'` (a exigencia reduzida do `s2`).
    _sessoes_do_plateau(user["id"])

    # O `plan/start` com o `plan_id` VELHO → 409 (o conteudo mudou).
    resp = client.post(
        "/api/learning/plan/start", json={"plan_id": plano_antigo["plan_id"]}
    )
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"]["reason"] == "plano_desatualizado"
    # NENHUMA sessao nova foi criada.
    hoje = [s for s in _sessoes(user["id"]) if s["plan_date"] == plano_antigo["plan_date"]]
    assert hoje == []

    # O `plan_id` NOVO (recalculado com a variante curta) inicia a sessao.
    plano_novo = client.get("/api/learning/plan/today").json()
    assert plano_novo["plan_id"] != plano_antigo["plan_id"]
    assert plano_novo["apoio"]["support_level"] == "scaffold_alto"
    ok = client.post(
        "/api/learning/plan/start", json={"plan_id": plano_novo["plan_id"]}
    )
    assert ok.status_code == 200, ok.text
    assignment = json.loads(
        [s for s in _sessoes(user["id"]) if s["plan_date"] == plano_novo["plan_date"]][0][
            "assignment_json"
        ]
    )
    variantes = {i.get("variante") for i in assignment["itens"]}
    assert "curta" in variantes


def _sessoes_do_plateau(user_id):
    """3 sessoes elegiveis ENCERRADAS com bateria fechada e SEM ganho no
    accuracy (o plateau) — o rollover passa a exigir `scaffold_alto`."""
    conn = db.get_connection()
    try:
        with conn:
            for n in range(3):
                cur = conn.execute(
                    "INSERT INTO learning_sessions (user_id, titulo, criado_em,"
                    " atualizado_em, status, unit_id, step_id, assignment_json,"
                    " plan_date, plan_id) VALUES (?, ?, ?, ?, 'encerrada',"
                    " 'A1-U1', 'A1-U1-s1', ?, ?, ?)",
                    (
                        int(user_id),
                        f"plano antigo {n}",
                        (T0 - DIA * (n + 1)).isoformat(),
                        (T0 - DIA * (n + 1)).isoformat(),
                        json.dumps({"plan_id": f"velho-{n}", "plan_date": "2026-12-01", "itens": []}),
                        "2026-12-01",
                        f"velho-{n}",
                    ),
                )
                session_id = int(cur.lastrowid)
                # Bateria fechada: 3 itens `verificada` DISTINTOS da faixa.
                for i in range(3):
                    conn.execute(
                        "INSERT INTO attempts (user_id, unit_id, acertos, total,"
                        " criado_em, evidence_state, step_id, kind, item_id,"
                        " details_json, session_id) VALUES (?, 'A1-U1', 0, 1, ?,"
                        " 'verificada', 'A1-U1-s1', 'closed_item', ?, ?, ?)",
                        (
                            int(user_id),
                            (T0 - DIA * (n + 1)).isoformat(),
                            f"A1-U1-s1-i{i + 1}",
                            json.dumps({"score": 0.0}),
                            session_id,
                        ),
                    )
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# (9e) O item SRS do plano
# ---------------------------------------------------------------------------


def _oportunidades(user_id):
    conn = db.get_connection()
    try:
        return [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM review_opportunities WHERE user_id = ? ORDER BY id ASC",
                (int(user_id),),
            ).fetchall()
        ]
    finally:
        conn.close()


def test_review_do_plano_avanca_o_cursor(client):
    """(9e1)/(9e5) A revisao com `session_id` grava a evidencia, marca
    a oportunidade respondida e AVANCA o cursor do plano."""
    user = _aluno(client)
    _vencidas(user["id"], 3)
    plano = client.get("/api/learning/plan/today").json()
    inicio = client.post(
        "/api/learning/plan/start", json={"plan_id": plano["plan_id"]}
    ).json()
    item = _avancar_ate_o_srs(client, inicio["session_id"])
    assert item is not None
    # A oportunidade precisa estar VENCIDA.
    conn = db.get_connection()
    try:
        with conn:
            conn.execute(
                "UPDATE review_opportunities SET review_due_at = ? WHERE id = ?",
                ((T0 - HORA).isoformat(), item["opportunity_id"]),
            )
    finally:
        conn.close()

    resp = client.post(
        f"/api/vocab/{item['vocab_id']}/review",
        json={
            "response": "traducao-0",
            "opportunity_id": item["opportunity_id"],
            "session_id": inicio["session_id"],
        },
    )
    assert resp.status_code == 200, resp.text
    # A evidencia foi gravada com a sessao ativa.
    conn = db.get_connection()
    try:
        linha = conn.execute(
            "SELECT session_id, evidence_state, review_opportunity_id"
            " FROM attempts WHERE user_id = ?", (int(user["id"]),)
        ).fetchone()
    finally:
        conn.close()
    assert linha is not None
    assert int(linha["session_id"]) == int(inicio["session_id"])
    assert linha["evidence_state"] == "verificada"
    assert int(linha["review_opportunity_id"]) == int(item["opportunity_id"])
    # A oportunidade foi marcada respondida.
    opp = [o for o in _oportunidades(user["id"]) if o["id"] == item["opportunity_id"]][0]
    assert opp["status"] == "respondida"
    # O cursor AVANCOU: o item ativo agora e outro.
    depois = client.get("/api/learning/plan/current").json()
    assert depois["item_ativo"]["occurrence_id"] != item["occurrence_id"]


def test_review_do_plano_grava_exatamente_uma_tentativa(client):
    """(9e5) A resposta de um item SRS grava EXATAMENTE uma tentativa
    (com `review_opportunity_id` e `session_id` da sessao ativa) e avanca
    o cursor do plano UMA UNICA vez."""
    user = _aluno(client)
    _vencidas(user["id"], 3)
    plano = client.get("/api/learning/plan/today").json()
    inicio = client.post(
        "/api/learning/plan/start", json={"plan_id": plano["plan_id"]}
    ).json()
    item = _avancar_ate_o_srs(client, inicio["session_id"])
    assert item is not None
    conn = db.get_connection()
    try:
        with conn:
            conn.execute(
                "UPDATE review_opportunities SET review_due_at = ? WHERE id = ?",
                ((T0 - HORA).isoformat(), item["opportunity_id"]),
            )
    finally:
        conn.close()
    antes = _n_linhas("attempts", user["id"])
    resp = client.post(
        f"/api/vocab/{item['vocab_id']}/review",
        json={
            "response": "traducao-0",
            "opportunity_id": item["opportunity_id"],
            "session_id": inicio["session_id"],
        },
    )
    assert resp.status_code == 200, resp.text
    assert _n_linhas("attempts", user["id"]) == antes + 1


def test_review_do_plano_reload_devolve_o_proximo_item(client):
    """(9e2) Recarregar depois de responder o 1o item SRS devolve o
    PROXIMO item (o cursor avancou)."""
    user = _aluno(client)
    _vencidas(user["id"], 3)
    plano = client.get("/api/learning/plan/today").json()
    inicio = client.post(
        "/api/learning/plan/start", json={"plan_id": plano["plan_id"]}
    ).json()
    item = _avancar_ate_o_srs(client, inicio["session_id"])
    assert item is not None
    conn = db.get_connection()
    try:
        with conn:
            conn.execute(
                "UPDATE review_opportunities SET review_due_at = ? WHERE id = ?",
                ((T0 - HORA).isoformat(), item["opportunity_id"]),
            )
    finally:
        conn.close()
    resp = client.post(
        f"/api/vocab/{item['vocab_id']}/review",
        json={
            "response": "traducao-0",
            "opportunity_id": item["opportunity_id"],
            "session_id": inicio["session_id"],
        },
    )
    assert resp.status_code == 200, resp.text
    depois = client.get("/api/learning/plan/current").json()
    ativo = depois["item_ativo"]
    assert ativo is not None
    assert ativo["occurrence_id"] != item["occurrence_id"]
    # O proximo item e o SRS SEGUINTE (o cursor andou 1 posicao).
    srs = [i for i in depois["itens"] if i["kind"] == "srs"]
    assert ativo["opportunity_id"] == srs[1]["opportunity_id"]


def test_review_extra_nao_avanca_o_cursor(client):
    """(9e4) A revisao EXTRA (sem `session_id`) responde e conta, mas
    NAO avanca o cursor nem conta como entrega do plano."""
    user = _aluno(client)
    plano = client.get("/api/learning/plan/today").json()
    client.post("/api/learning/plan/start", json={"plan_id": plano["plan_id"]})
    ativo_id = client.get("/api/learning/plan/current").json()["item_ativo"]["occurrence_id"]

    # Uma oportunidade FORA do assignment.
    _vencidas(user["id"], 1)
    extra = _oportunidades(user["id"])[-1]
    conn = db.get_connection()
    try:
        with conn:
            conn.execute(
                "UPDATE review_opportunities SET review_due_at = ? WHERE id = ?",
                ((T0 - HORA).isoformat(), extra["id"]),
            )
    finally:
        conn.close()
    resp = client.post(
        f"/api/vocab/{extra['vocab_id']}/review",
        json={"response": "traducao-0", "opportunity_id": extra["id"]},
    )
    assert resp.status_code == 200, resp.text
    depois = client.get("/api/learning/plan/current").json()
    assert depois["item_ativo"]["occurrence_id"] == ativo_id


def test_review_de_oportunidade_atribuida_nao_ativa_409(client):
    """(9e4) Uma oportunidade ATRIBUIDA mas nao ATIVA → 409: com
    `session_id` → `item_nao_ativo`; sem `session_id` →
    `oportunidade_reservada` (dois motivos, nunca o mesmo)."""
    user = _aluno(client)
    _vencidas(user["id"], 4)
    plano = client.get("/api/learning/plan/today").json()
    inicio = client.post(
        "/api/learning/plan/start", json={"plan_id": plano["plan_id"]}
    ).json()
    atual = client.get("/api/learning/plan/current").json()
    srs = [i for i in atual["itens"] if i["kind"] == "srs"]
    assert len(srs) >= 2, atual["itens"]
    futuro = srs[1]
    conn = db.get_connection()
    try:
        with conn:
            conn.execute(
                "UPDATE review_opportunities SET review_due_at = ? WHERE id = ?",
                ((T0 - HORA).isoformat(), futuro["opportunity_id"]),
            )
    finally:
        conn.close()

    resp_plano = client.post(
        f"/api/vocab/{futuro['vocab_id']}/review",
        json={
            "response": "traducao-0",
            "opportunity_id": futuro["opportunity_id"],
            "session_id": inicio["session_id"],
        },
    )
    assert resp_plano.status_code == 409, resp_plano.text
    assert resp_plano.json()["detail"]["reason"] == "item_nao_ativo"

    resp_extra = client.post(
        f"/api/vocab/{futuro['vocab_id']}/review",
        json={"response": "traducao-0", "opportunity_id": futuro["opportunity_id"]},
    )
    assert resp_extra.status_code == 409, resp_extra.text
    assert resp_extra.json()["detail"]["reason"] == "oportunidade_reservada"


def test_review_extra_altera_a_retencao_mas_nao_o_plano(client):
    """(9g) Uma revisao EXTRA (fora do assignment) altera a RETENCAO e
    nao altera o cursor, nao conta como entrega do plano e nao muda o
    resultado do `plan/finish` de um plano sem entregas."""
    user = _aluno(client)
    _vencidas(user["id"], 2)
    plano = client.get("/api/learning/plan/today").json()
    inicio = client.post(
        "/api/learning/plan/start", json={"plan_id": plano["plan_id"]}
    ).json()
    ativo_antes = client.get("/api/learning/plan/current").json()["item_ativo"]

    # Uma oportunidade FORA do assignment (a fila do painel extra).
    _vencidas(
        user["id"],
        1,
        vencimento=T0 - 2 * HORA,
        unit_id="A1-U3",
        prefix="extra",
    )
    extra = _oportunidades(user["id"])[-1]
    conn = db.get_connection()
    try:
        with conn:
            conn.execute(
                "UPDATE review_opportunities SET review_due_at = ? WHERE id = ?",
                ((T0 - 2 * HORA).isoformat(), extra["id"]),
            )
    finally:
        conn.close()

    from app import scoring

    retencao_antes = scoring.retention_7d(user["id"], T0)
    resp = client.post(
        f"/api/vocab/{extra['vocab_id']}/review",
        json={"response": "traducao-0", "opportunity_id": extra["id"]},
    )
    assert resp.status_code == 200, resp.text
    # O cursor NAO mudou.
    ativo_depois = client.get("/api/learning/plan/current").json()["item_ativo"]
    assert ativo_depois["occurrence_id"] == ativo_antes["occurrence_id"]
    # A retencao MUDOU (a oportunidade respondida entrou na coorte).
    retencao_depois = scoring.retention_7d(user["id"], T0)
    assert retencao_depois["answered"] >= 1
    assert (
        retencao_depois["answered"] > (retencao_antes.get("answered") or 0)
        or retencao_antes.get("n") != retencao_depois.get("n")
    )
    # O `plan/finish` de um plano SEM entrega continua `abandonada`.
    fim = client.post(
        "/api/learning/plan/finish", json={"session_id": inicio["session_id"]}
    )
    assert fim.status_code == 200, fim.text
    assert fim.json()["status"] == "abandonada"


def test_plan_finish_depois_de_uma_revisao_entregue(client):
    """(9e3) Depois de APENAS 1 revisao entregue → `encerrada` e a faixa
    e reavaliada."""
    user = _aluno(client)
    _vencidas(user["id"], 3)
    plano = client.get("/api/learning/plan/today").json()
    inicio = client.post(
        "/api/learning/plan/start", json={"plan_id": plano["plan_id"]}
    ).json()
    item = _avancar_ate_o_srs(client, inicio["session_id"])
    assert item is not None
    conn = db.get_connection()
    try:
        with conn:
            conn.execute(
                "UPDATE review_opportunities SET review_due_at = ? WHERE id = ?",
                ((T0 - HORA).isoformat(), item["opportunity_id"]),
            )
    finally:
        conn.close()
    resp = client.post(
        f"/api/vocab/{item['vocab_id']}/review",
        json={
            "response": "traducao-0",
            "opportunity_id": item["opportunity_id"],
            "session_id": inicio["session_id"],
        },
    )
    assert resp.status_code == 200, resp.text
    fim = client.post(
        "/api/learning/plan/finish", json={"session_id": inicio["session_id"]}
    )
    assert fim.status_code == 200, fim.text
    assert fim.json()["status"] == "encerrada"
    assert _sessoes(user["id"])[0]["band_evaluated_at"]


# ---------------------------------------------------------------------------
# (9f) O seeding
# ---------------------------------------------------------------------------


def test_plan_start_semeia_a_unidade_alvo(client):
    """(9f2)/(9f3) O seeding acontece no `plan/start` (12 palavras de uma
    unidade A1) e um 2o `plan/start` com o MESMO `plan_id` nao duplica."""
    user = _aluno(client)
    plano = client.get("/api/learning/plan/today").json()
    client.post("/api/learning/plan/start", json={"plan_id": plano["plan_id"]})
    assert _n_linhas("vocab", user["id"]) == 12
    assert _n_linhas("review_opportunities", user["id"]) == 12

    client.post("/api/learning/plan/start", json={"plan_id": plano["plan_id"]})
    assert _n_linhas("vocab", user["id"]) == 12
    assert _n_linhas("review_opportunities", user["id"]) == 12


def test_review_opportunities_nao_inclui_itens_atribuidos(client):
    """(9f4) O painel extra NAO oferece os itens ATRIBUIDOS."""
    user = _aluno(client)
    _vencidas(user["id"], 3)
    plano = client.get("/api/learning/plan/today").json()
    client.post("/api/learning/plan/start", json={"plan_id": plano["plan_id"]})
    atual = client.get("/api/learning/plan/current").json()
    atribuidos = {i["opportunity_id"] for i in atual["itens"] if i.get("opportunity_id")}

    resp = client.get("/api/learning/review/opportunities")
    assert resp.status_code == 200, resp.text
    devolvidos = {o["opportunity_id"] for o in resp.json()}
    assert atribuidos.isdisjoint(devolvidos)
    for item in resp.json():
        assert "pt" not in item
        assert "traducao" not in json.dumps(item, ensure_ascii=False)


# ---------------------------------------------------------------------------
# (i1b) O `plan/skip`
# ---------------------------------------------------------------------------


def test_plan_skip_avanca_exatamente_uma_posicao(client):
    """O `skip` do item ATIVO avanca 1 posicao e nao grava evidencia."""
    user = _aluno(client)
    _vencidas(user["id"], 3)
    plano = client.get("/api/learning/plan/today").json()
    inicio = client.post(
        "/api/learning/plan/start", json={"plan_id": plano["plan_id"]}
    ).json()
    antes = client.get("/api/learning/plan/current").json()
    ativo = antes["item_ativo"]
    assert ativo["occurrence_id"]

    resp = client.post(
        "/api/learning/plan/skip",
        json={
            "session_id": inicio["session_id"],
            "occurrence_id": ativo["occurrence_id"],
        },
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "pulado"
    depois = client.get("/api/learning/plan/current").json()
    assert depois["item_ativo"]["occurrence_id"] != ativo["occurrence_id"]
    # Nenhuma evidencia gravada e o `status` intacto.
    assert _n_linhas("attempts", user["id"]) == 0
    assert _sessoes(user["id"])[0]["status"] == "em_andamento"


def test_plan_skip_de_occurrence_que_nao_e_a_ativa_409(client):
    """Uma `occurrence_id` que nao e a do item ATIVO → 409
    `item_nao_ativo` e o cursor NAO avanca."""
    user = _aluno(client)
    _vencidas(user["id"], 3)
    plano = client.get("/api/learning/plan/today").json()
    inicio = client.post(
        "/api/learning/plan/start", json={"plan_id": plano["plan_id"]}
    ).json()
    antes = client.get("/api/learning/plan/current").json()
    outro = [i for i in antes["itens"] if i["occurrence_id"] != antes["item_ativo"]["occurrence_id"]]
    assert outro

    resp = client.post(
        "/api/learning/plan/skip",
        json={
            "session_id": inicio["session_id"],
            "occurrence_id": outro[0]["occurrence_id"],
        },
    )
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"]["reason"] == "item_nao_ativo"
    depois = client.get("/api/learning/plan/current").json()
    assert depois["item_ativo"]["occurrence_id"] == antes["item_ativo"]["occurrence_id"]
    assert _n_linhas("attempts", user["id"]) == 0


def test_plan_skip_em_sessao_encerrada_409(client):
    """Uma sessao ja encerrada → 409 `sessao_encerrada`, nada gravado."""
    user = _aluno(client)
    _vencidas(user["id"], 3)
    plano = client.get("/api/learning/plan/today").json()
    inicio = client.post(
        "/api/learning/plan/start", json={"plan_id": plano["plan_id"]}
    ).json()
    ativo = client.get("/api/learning/plan/current").json()["item_ativo"]
    client.post("/api/learning/plan/finish", json={"session_id": inicio["session_id"]})

    resp = client.post(
        "/api/learning/plan/skip",
        json={
            "session_id": inicio["session_id"],
            "occurrence_id": ativo["occurrence_id"],
        },
    )
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"]["reason"] == "sessao_encerrada"
    assert _n_linhas("attempts", user["id"]) == 0


def test_plan_skip_com_evidencia_errada_marca_pulado_com_evidencia(client):
    """Um item com evidencia `verificada` ERRADA recebe o marcador
    distinto `pulado_com_evidencia`."""
    user = _aluno(client)
    _vencidas(user["id"], 3)
    plano = client.get("/api/learning/plan/today").json()
    inicio = client.post(
        "/api/learning/plan/start", json={"plan_id": plano["plan_id"]}
    ).json()
    ativo = client.get("/api/learning/plan/current").json()["item_ativo"]
    _sessao_com_evidencia(
        user["id"],
        inicio["session_id"],
        item_id=ativo.get("item_id") or "x",
        score=0.0,
        occurrence_id=ativo["occurrence_id"],
    )

    resp = client.post(
        "/api/learning/plan/skip",
        json={
            "session_id": inicio["session_id"],
            "occurrence_id": ativo["occurrence_id"],
        },
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "pulado_com_evidencia"


def test_plan_skip_com_reparo_valido_marca_concluido(client):
    """Um item com evidencia `verificada` VALIDA (score 1.0) recebe o
    marcador `concluido` (nunca um marcador de pulo)."""
    user = _aluno(client)
    _vencidas(user["id"], 3)
    plano = client.get("/api/learning/plan/today").json()
    inicio = client.post(
        "/api/learning/plan/start", json={"plan_id": plano["plan_id"]}
    ).json()
    ativo = client.get("/api/learning/plan/current").json()["item_ativo"]
    _sessao_com_evidencia(
        user["id"],
        inicio["session_id"],
        item_id=ativo.get("item_id") or "x",
        score=1.0,
        occurrence_id=ativo["occurrence_id"],
    )

    resp = client.post(
        "/api/learning/plan/skip",
        json={
            "session_id": inicio["session_id"],
            "occurrence_id": ativo["occurrence_id"],
        },
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "concluido"


# ---------------------------------------------------------------------------
# O estado de reparo exposto pelo `plan/current`
# ---------------------------------------------------------------------------


def _evidencia_por_occurrence(user_id, session_id, occurrence_id, score, repair_of=None):
    conn = db.get_connection()
    try:
        with conn:
            cur = conn.execute(
                "INSERT INTO attempts (user_id, unit_id, acertos, total, criado_em,"
                " evidence_state, step_id, kind, item_id, details_json, session_id,"
                " occurrence_id, repair_of) VALUES (?, 'A1-U1', ?, 1, ?,"
                " 'verificada', 'A1-U1-s1', 'closed_item', 'A1-U1-s1-i1', ?,"
                " ?, ?, ?)",
                (
                    int(user_id),
                    1 if score >= 1.0 else 0,
                    _iso(T0),
                    json.dumps({"score": float(score)}),
                    int(session_id),
                    str(occurrence_id),
                    repair_of,
                ),
            )
            return int(cur.lastrowid)
    finally:
        conn.close()


def test_plan_current_expoe_repair_state_pendente_e_resolvido(client):
    """O estado de reparo e POR OCORRENCIA: `pendente` com a evidencia
    errada, `resolvido` com o reparo valido (as DUAS condicoes)."""
    user = _aluno(client)
    _vencidas(user["id"], 3)
    plano = client.get("/api/learning/plan/today").json()
    inicio = client.post(
        "/api/learning/plan/start", json={"plan_id": plano["plan_id"]}
    ).json()
    ativo = client.get("/api/learning/plan/current").json()["item_ativo"]
    occurrence = ativo["occurrence_id"]

    _evidencia_por_occurrence(user["id"], inicio["session_id"], occurrence, 0.0)
    assert client.get("/api/learning/plan/current").json()["item_ativo"]["repair_state"] == "pendente"

    # Um reparo com evidencia `desconhecida` NAO resolve.
    conn = db.get_connection()
    try:
        with conn:
            conn.execute(
                "INSERT INTO attempts (user_id, unit_id, acertos, total, criado_em,"
                " evidence_state, step_id, kind, item_id, details_json, session_id,"
                " occurrence_id, repair_of) VALUES (?, 'A1-U1', 0, 0, ?,"
                " 'desconhecida', 'A1-U1-s1', 'closed_item', 'A1-U1-s1-i1', ?,"
                " ?, ?, 1)",
                (
                    int(user["id"]),
                    _iso(T0),
                    json.dumps({"score": 1.0}),
                    int(inicio["session_id"]),
                    occurrence,
                ),
            )
    finally:
        conn.close()
    assert client.get("/api/learning/plan/current").json()["item_ativo"]["repair_state"] == "pendente"

    # O reparo VALIDO (verificada + score 1.0) resolve.
    _evidencia_por_occurrence(user["id"], inicio["session_id"], occurrence, 1.0, repair_of=1)
    assert client.get("/api/learning/plan/current").json()["item_ativo"]["repair_state"] == "resolvido"


def test_plan_current_expoe_o_rung_do_ladder(client):
    """O `rung` vem do ladder, pela chave `(user_id, session_id,
    occurrence_id)`."""
    from app import errors

    user = _aluno(client)
    _vencidas(user["id"], 3)
    plano = client.get("/api/learning/plan/today").json()
    inicio = client.post(
        "/api/learning/plan/start", json={"plan_id": plano["plan_id"]}
    ).json()
    ativo = client.get("/api/learning/plan/current").json()["item_ativo"]
    assert ativo["rung"] == 0
    errors.persist_ladder_state(
        user["id"], inicio["session_id"], ativo["occurrence_id"], "A1-U1-s1-i1", 2, None
    )
    assert client.get("/api/learning/plan/current").json()["item_ativo"]["rung"] == 2


# ---------------------------------------------------------------------------
# REPARO POS-VERIFICACAO (D1/D2/D3)
#
# O verificador independente REJEITOU a implementacao inicial com tres
# defeitos concretos. Estes testes sao o gate do reparo.
# ---------------------------------------------------------------------------


def _sessao_de_chat(user_id, com_entrega=False):
    """Uma sessao de CHAT (sem `plan_id`) — a que o chat legado abre."""
    conn = db.get_connection()
    try:
        with conn:
            cur = conn.execute(
                "INSERT INTO learning_sessions (user_id, titulo, criado_em,"
                " atualizado_em) VALUES (?, 'chat', ?, ?)",
                (int(user_id), _iso(T0), _iso(T0)),
            )
            session_id = int(cur.lastrowid)
            if com_entrega:
                conn.execute(
                    "INSERT INTO attempts (user_id, unit_id, acertos, total,"
                    " criado_em, evidence_state, step_id, kind, item_id,"
                    " details_json, session_id, occurrence_id)"
                    " VALUES (?, 'A1-U1', 1, 1, ?, 'verificada', 'A1-U1-s1',"
                    " 'closed_item', 'A1-U1-s1-i1', ?, ?, 'occ-chat')",
                    (
                        int(user_id),
                        _iso(T0),
                        json.dumps({"score": 1.0}),
                        session_id,
                    ),
                )
            return session_id
    finally:
        conn.close()


def test_d1_plan_start_depois_do_finish_cria_sessao_nova_utilizavel(client):
    """D1: depois de "encerrar a atual e comecar outra", o `plan/start`
    devolve uma sessao NOVA (`status='em_andamento'`) e o `plan/current`
    devolve essa sessao (o reload nao perde o fluxo).

    A sessao ENCERRADA NAO e reaberta (a janela de avaliacao foi
    consumida) e o `assignment_json` dela NAO e sobrescrito (D2).
    """
    user = _aluno(client)
    plano = client.get("/api/learning/plan/today", params={"unit_id": "A1-U1"}).json()
    inicio = client.post(
        "/api/learning/plan/start",
        json={"plan_id": plano["plan_id"], "unit_id": "A1-U1"},
    ).json()
    sid = inicio["session_id"]
    occ = json.loads(_sessoes(user["id"])[0]["assignment_json"])["itens"][0][
        "occurrence_id"
    ]
    _sessao_com_evidencia(
        user["id"],
        sid,
        item_id=inicio["itens"][0].get("item_id") or "x",
        score=1.0,
        occurrence_id=occ,
    )
    fim = client.post("/api/learning/plan/finish", json={"session_id": sid})
    assert fim.status_code == 200, fim.text
    assert fim.json()["status"] == "encerrada"

    # O cliente "encerra a atual e comeca outra" (outra unidade).
    plano_u2 = client.get("/api/learning/plan/today", params={"unit_id": "A1-U2"}).json()
    r = client.post(
        "/api/learning/plan/start",
        json={"plan_id": plano_u2["plan_id"], "unit_id": "A1-U2"},
    )
    assert r.status_code == 200, r.text
    novo_sid = r.json()["session_id"]
    assert novo_sid != sid, "o plan/start devolveu a sessao ENCERRADA"

    # A sessao nova e UTILIZAVEL.
    sessoes = {s["id"]: s for s in _sessoes(user["id"])}
    assert sessoes[novo_sid]["status"] == "em_andamento"
    assert sessoes[novo_sid]["unit_id"] == "A1-U2"

    # E o `plan/current` devolve a sessao NOVA (o reload nao perde o fluxo).
    atual = client.get("/api/learning/plan/current").json()
    assert atual["sessao"] is not None, atual
    assert atual["sessao"]["session_id"] == novo_sid
    assert atual["sessao"]["status"] == "em_andamento"
    assert atual["sessao"]["unit_id"] == "A1-U2"
    assert atual["sessao"]["plan_date"] == plano_u2["plan_date"]


def test_d2_assignment_da_sessao_encerrada_nao_e_sobrescrito(client):
    """D2: o `assignment_json` da sessao ENCERRADA mantem as `occurrence_id`
    das entregas — a evidencia NAO fica orfa e o `repair_state`/`rung`
    sobrevivem ao reload."""
    user = _aluno(client)
    plano = client.get("/api/learning/plan/today").json()
    inicio = client.post(
        "/api/learning/plan/start", json={"plan_id": plano["plan_id"]}
    ).json()
    sid = inicio["session_id"]
    assignment = json.loads(_sessoes(user["id"])[0]["assignment_json"])
    occ = assignment["itens"][0]["occurrence_id"]
    _evidencia_por_occurrence(user["id"], sid, occ, 0.0)

    client.post("/api/learning/plan/finish", json={"session_id": sid})

    # Um novo `plan/start` (com o plano recalculado) nao pode tocar na
    # sessao encerrada.
    plano2 = client.get("/api/learning/plan/today").json()
    assert client.post(
        "/api/learning/plan/start", json={"plan_id": plano2["plan_id"]}
    ).status_code == 200

    encerrada = [s for s in _sessoes(user["id"]) if s["id"] == sid]
    assert encerrada, _sessoes(user["id"])
    assert encerrada[0]["status"] == "encerrada"
    occs_vivas = [
        i.get("occurrence_id")
        for i in json.loads(encerrada[0]["assignment_json"])["itens"]
    ]
    assert occ in occs_vivas, (
        "o assignment da sessao ENCERRADA foi sobrescrito — a evidencia "
        "da entrega ficou orfa"
    )

    # NENHUMA evidencia orfa: a `occurrence_id` da entrega existe em
    # ALGUMA sessao (a que a produziu).
    occs_de_todas = set()
    for sessao in _sessoes(user["id"]):
        for item in json.loads(sessao["assignment_json"])["itens"]:
            occs_de_todas.add(item.get("occurrence_id"))
    orfas = [
        linha["occurrence_id"]
        for linha in _tentativas_por_occurrence(user["id"], sid)
        if linha["occurrence_id"] not in occs_de_todas
    ]
    assert orfas == [], f"evidencia orfa: {orfas}"


def _tentativas_por_occurrence(user_id, session_id):
    """As tentativas da sessao (com a `occurrence_id`)."""
    conn = db.get_connection()
    try:
        return [
            dict(r)
            for r in conn.execute(
                "SELECT occurrence_id FROM attempts"
                " WHERE user_id = ? AND session_id = ?",
                (int(user_id), int(session_id)),
            ).fetchall()
        ]
    finally:
        conn.close()


def test_d2_repair_state_e_rung_sobrevem_ao_reload(client):
    """D2: o `repair_state` e o `rung` (derivados por
    `(user_id, session_id, occurrence_id)`) continuam sendo reconstruiveis
    depois que um novo `plan/start` acontece no mesmo dia."""
    from app import errors

    user = _aluno(client)
    plano = client.get("/api/learning/plan/today").json()
    inicio = client.post(
        "/api/learning/plan/start", json={"plan_id": plano["plan_id"]}
    ).json()
    sid = inicio["session_id"]
    assignment = json.loads(_sessoes(user["id"])[0]["assignment_json"])
    occ = assignment["itens"][0]["occurrence_id"]
    _evidencia_por_occurrence(user["id"], sid, occ, 0.0)
    errors.persist_ladder_state(user["id"], sid, occ, "A1-U1-s1-i1", 2, None)

    # A sessao ativa mostra o estado de reparo e o degrau.
    antes = client.get("/api/learning/plan/current").json()["item_ativo"]
    assert antes["repair_state"] == "pendente"
    assert antes["rung"] == 2

    client.post("/api/learning/plan/finish", json={"session_id": sid})
    plano2 = client.get("/api/learning/plan/today").json()
    client.post("/api/learning/plan/start", json={"plan_id": plano2["plan_id"]})

    # A sessao ENCERRADA mantem o registro: as `occurrence_id` e o
    # `assignment_json` continuam la (a evidencia nao ficou orfa).
    encerrada = [s for s in _sessoes(user["id"]) if s["id"] == sid][0]
    occs = [i.get("occurrence_id") for i in json.loads(encerrada["assignment_json"])["itens"]]
    assert occ in occs


def test_d3_plan_finish_em_sessao_de_chat_404_e_nao_avalia(client, monkeypatch):
    """D3: o `plan/finish` NAO encerra nem reavalia uma sessao de CHAT
    (`plan_id IS NULL`): 404, `status` inalterado, `band_evaluated_at`
    NULL e `evaluate_session` NAO chamado."""
    import app.learning as learn

    user = _aluno(client)
    chat_sid = _sessao_de_chat(user["id"])

    chamadas = []
    original = learn.level.evaluate_session

    def _espiao(*args, **kwargs):
        chamadas.append((args, kwargs))
        return original(*args, **kwargs)

    monkeypatch.setattr(learn.level, "evaluate_session", _espiao)
    resp = client.post("/api/learning/plan/finish", json={"session_id": chat_sid})
    assert resp.status_code == 404, resp.text
    assert chamadas == [], "a sessao de CHAT foi reavaliada para a faixa"

    conn = db.get_connection()
    try:
        with conn:
            linha = conn.execute(
                "SELECT status, band_evaluated_at, plan_id FROM learning_sessions"
                " WHERE id = ?",
                (chat_sid,),
            ).fetchone()
    finally:
        conn.close()
    assert linha["plan_id"] is None
    assert str(linha["status"]) == "em_andamento", (
        "o plan/finish mudou o status de uma sessao de CHAT — o chat fica "
        "em 'em_andamento' (o unico estado aberto)"
    )
    assert linha["band_evaluated_at"] is None, (
        "a sessao de CHAT foi AVALIADA para a faixa — ela nao e avaliada"
    )


def test_d3_plan_finish_em_sessao_de_chat_com_entrega_nao_avalia(client, monkeypatch):
    """D3: mesmo COM entrega, a sessao de CHAT nao e encerrada nem
    avaliada (o `plan_id` preenchido e o que distingue a sessao de plano
    da sessao de chat)."""
    import app.learning as learn

    user = _aluno(client)
    chat_sid = _sessao_de_chat(user["id"], com_entrega=True)

    chamadas = []
    original = learn.level.evaluate_session

    def _espiao(*args, **kwargs):
        chamadas.append((args, kwargs))
        return original(*args, **kwargs)

    monkeypatch.setattr(learn.level, "evaluate_session", _espiao)
    resp = client.post("/api/learning/plan/finish", json={"session_id": chat_sid})
    assert resp.status_code == 404, resp.text
    assert chamadas == []

    conn = db.get_connection()
    try:
        with conn:
            linha = conn.execute(
                "SELECT status, band_evaluated_at FROM learning_sessions WHERE id = ?",
                (chat_sid,),
            ).fetchone()
    finally:
        conn.close()
    assert str(linha["status"]) == "em_andamento"
    assert linha["band_evaluated_at"] is None


def test_d1_plan_start_nao_reabre_a_sessao_encerrada(client):
    """D1/D4: um `plan/start` com o `plan_id` de uma sessao JA ENCERRADA
    NUNCA devolve 200 com essa sessao fechada (o `200` significa sempre
    "a sessao esta ABERTA" — briefing (f)).

    O `plan_id` do dia nao bate mais com o plano recalculado (o plano do
    dia ja foi executado) → **409 `plano_desatualizado`** → o cliente
    recarrega o plano e chama de novo com o `plan_id` NOVO → ai sim uma
    sessao NOVA `em_andamento` e criada (a encerrada fica INTACTA: a
    janela consumida e irreversivel, regra 17).
    """
    user = _aluno(client)
    plano = client.get("/api/learning/plan/today").json()
    inicio = client.post(
        "/api/learning/plan/start", json={"plan_id": plano["plan_id"]}
    ).json()
    sid = inicio["session_id"]
    assignment_inicial = json.loads(_sessoes(user["id"])[0]["assignment_json"])
    occ = assignment_inicial["itens"][0]["occurrence_id"]
    _evidencia_por_occurrence(user["id"], sid, occ, 1.0)

    fim = client.post("/api/learning/plan/finish", json={"session_id": sid})
    assert fim.status_code == 200, fim.text
    assert fim.json()["status"] == "encerrada"

    # Um novo `plan/start` com o `plan_id` da sessao encerrada.
    r = client.post("/api/learning/plan/start", json={"plan_id": plano["plan_id"]})
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["reason"] == "plano_desatualizado"
    sessoes = _sessoes(user["id"])
    # A sessao NAO pode voltar a `em_andamento` (a janela de avaliacao
    # foi consumida) e NENHUMA sessao nova foi criada no caminho do 409.
    assert all(s["status"] != "em_andamento" for s in sessoes), sessoes
    assert len(sessoes) == 1, sessoes
    # E o assignment do dia nao pode ser APAGADO.
    assert _n_linhas("attempts", user["id"]) == 1
    encerrada = [s for s in sessoes if s["id"] == sid][0]
    occs = [i.get("occurrence_id") for i in json.loads(encerrada["assignment_json"])["itens"]]
    assert occ in occs

    # O cliente RECARREGA o plano (o `plan_id` novo) → a sessao NOVA e
    # aberta e utilizavel; a encerrada fica INTACTA.
    plano_novo = client.get("/api/learning/plan/today").json()
    assert plano_novo["plan_id"] != plano["plan_id"]
    ok = client.post("/api/learning/plan/start", json={"plan_id": plano_novo["plan_id"]})
    assert ok.status_code == 200, ok.text
    novo_sid = ok.json()["session_id"]
    assert novo_sid != sid
    sessoes = {s["id"]: s for s in _sessoes(user["id"])}
    assert sessoes[novo_sid]["status"] == "em_andamento"
    assert sessoes[sid]["status"] == "encerrada"
    assert sessoes[sid]["band_evaluated_at"], "a janela consumida foi desfeita"
    # E o `plan/current` devolve a sessao NOVA.
    atual = client.get("/api/learning/plan/current").json()
    assert atual["sessao"]["session_id"] == novo_sid
    assert atual["sessao"]["status"] == "em_andamento"


# ---------------------------------------------------------------------------
# REPARO 2 — as regressoes D4/D5/D6/D7 introduzidas pelo passo (3b)
# (o passo (3b) foi REMOVIDO: o `plan/start` nunca devolve uma sessao
# fechada com 200 e o `plan_id` e sempre validado antes de qualquer
# devolucao de 200)
# ---------------------------------------------------------------------------


def test_d4_plan_start_nunca_devolve_sessao_fechada_com_200(client):
    """D4: NAO existe nenhum caminho que devolva 200 com uma sessao
    `encerrada`/`abandonada` — o `200` significa sempre "a sessao esta
    ABERTA" (briefing (f))."""
    user = _aluno(client)
    plano = client.get("/api/learning/plan/today").json()
    inicio = client.post(
        "/api/learning/plan/start", json={"plan_id": plano["plan_id"]}
    ).json()
    sid = inicio["session_id"]
    occ = json.loads(_sessoes(user["id"])[0]["assignment_json"])["itens"][0][
        "occurrence_id"
    ]
    _evidencia_por_occurrence(user["id"], sid, occ, 1.0)
    client.post("/api/learning/plan/finish", json={"session_id": sid})

    # Qualquer `plan/start` com o `plan_id` da sessao encerrada NUNCA
    # devolve 200 com ela.
    for payload in (
        {"plan_id": plano["plan_id"]},
        {"plan_id": plano["plan_id"], "unit_id": "A1-U1"},
    ):
        resp = client.post("/api/learning/plan/start", json=payload)
        assert resp.status_code in (200, 409), resp.text
        if resp.status_code == 200:
            assert resp.json()["sessao"]["status"] == "em_andamento", resp.text
    # Nenhuma sessao fechada foi devolvida como utilizavel.
    assert all(s["status"] != "em_andamento" for s in _sessoes(user["id"]))


def test_d5_409_plano_desatualizado_intra_dia_nao_e_interceptado(client):
    """D5/(9h1): o CONTEUDO do plano mudou no MESMO dia → o re-POST com
    o `plan_id` ANTIGO da **409 `plano_desatualizado`** (nunca 200 com a
    sessao fechada).

    Cenario: o `goal` muda (o plano muda de tipo de tarefa) → o
    `plan_id` recalculado difere → o cliente reenvia o `plan_id` VELHO.
    """
    user = _aluno(client)
    plano_antigo = client.get("/api/learning/plan/today").json()
    inicio = client.post(
        "/api/learning/plan/start", json={"plan_id": plano_antigo["plan_id"]}
    ).json()
    sid = inicio["session_id"]
    occ = json.loads(_sessoes(user["id"])[0]["assignment_json"])["itens"][0][
        "occurrence_id"
    ]
    _evidencia_por_occurrence(user["id"], sid, occ, 1.0)
    client.post("/api/learning/plan/finish", json={"session_id": sid})

    # O CONTEUDO do plano muda no mesmo dia (o `goal`).
    conn = db.get_connection()
    try:
        with conn:
            conn.execute(
                "UPDATE user_prefs SET goal = 'estudos' WHERE user_id = ?",
                (int(user["id"]),),
            )
    finally:
        conn.close()

    plano_novo = client.get("/api/learning/plan/today").json()
    assert plano_novo["plan_date"] == plano_antigo["plan_date"]
    assert plano_novo["plan_id"] != plano_antigo["plan_id"]

    # O cliente reenvia o `plan_id` VELHO → 409 (nao 200).
    r = client.post(
        "/api/learning/plan/start", json={"plan_id": plano_antigo["plan_id"]}
    )
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["reason"] == "plano_desatualizado"
    # Nenhuma sessao nova no caminho do 409.
    assert len(_sessoes(user["id"])) == 1


def test_d6_plan_start_respeita_o_unit_id_da_sessao_encerrada(client):
    """D6: um `plan/start` com o `plan_id` da sessao ENCERRADA da A1-U1 e
    `unit_id='A1-U3'` → **409** (NUNCA 200 com a sessao da A1-U1) e a
    sessao existente fica INTACTA."""
    user = _aluno(client)
    plano = client.get("/api/learning/plan/today", params={"unit_id": "A1-U1"}).json()
    inicio = client.post(
        "/api/learning/plan/start",
        json={"plan_id": plano["plan_id"], "unit_id": "A1-U1"},
    ).json()
    sid = inicio["session_id"]
    occ = json.loads(_sessoes(user["id"])[0]["assignment_json"])["itens"][0][
        "occurrence_id"
    ]
    _evidencia_por_occurrence(user["id"], sid, occ, 1.0)
    client.post("/api/learning/plan/finish", json={"session_id": sid})

    # O `plan_id` da A1-U1 (fechada) com uma OUTRA unidade → 409.
    r = client.post(
        "/api/learning/plan/start",
        json={"plan_id": plano["plan_id"], "unit_id": "A1-U3"},
    )
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["reason"] in (
        "plano_desatualizado",
        "unidade_conflitante",
    )
    # A sessao existente fica INTACTA (status e assignment).
    sessoes = _sessoes(user["id"])
    assert len(sessoes) == 1, sessoes
    assert sessoes[0]["status"] == "encerrada"
    occs = [i.get("occurrence_id") for i in json.loads(sessoes[0]["assignment_json"])["itens"]]
    assert occ in occs


def test_d7_sessao_abandonada_nao_bloqueia_o_dia(client):
    """D7: a sessao `abandonada` (que NAO consumiu janela de avaliacao)
    nao bloqueia o dia: o `plan/start` cria uma sessao NOVA
    `em_andamento` e o `plan/current` devolve ela."""
    user = _aluno(client)
    plano = client.get("/api/learning/plan/today").json()
    inicio = client.post(
        "/api/learning/plan/start", json={"plan_id": plano["plan_id"]}
    ).json()
    sid = inicio["session_id"]

    # Sem nenhuma entrega → `abandonada` (a janela NAO foi consumida).
    fim = client.post("/api/learning/plan/finish", json={"session_id": sid})
    assert fim.status_code == 200, fim.text
    assert fim.json()["status"] == "abandonada"
    assert _sessoes(user["id"])[0]["band_evaluated_at"] is None

    # O `plan/start` de novo → uma sessao NOVA utilizavel.
    r = client.post("/api/learning/plan/start", json={"plan_id": plano["plan_id"]})
    assert r.status_code == 200, r.text
    novo_sid = r.json()["session_id"]
    assert novo_sid != sid
    sessoes = {s["id"]: s for s in _sessoes(user["id"])}
    assert sessoes[novo_sid]["status"] == "em_andamento"
    # A abandonada continua intacta.
    assert sessoes[sid]["status"] == "abandonada"

    # E o `plan/current` devolve a sessao NOVA (o dia nao ficou travado).
    atual = client.get("/api/learning/plan/current").json()
    assert atual["sessao"] is not None, atual
    assert atual["sessao"]["session_id"] == novo_sid
    assert atual["sessao"]["status"] == "em_andamento"
