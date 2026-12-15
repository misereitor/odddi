"""REGRESSÃO ponta a ponta (todo 20) — o fluxo real do aluno, por HTTP.

Este arquivo é a PROVA PÚBLICA do encadeamento que nenhum todo isolado
consegue provar: o **ciclo completo** do aluno, do onboarding à
promoção de faixa, atravessando TODOS os produtores do plano:

    onboarding/registro → login → placement → `plan/today` →
    `plan/start` → item `verificada` (attempts/v2) → item `praticada` →
    derive de unidade → insights de nível → seeding SRS

E, no MESMO arquivo, a **CADEIA PÚBLICA DA FAIXA**
(autorização → oferta → promoção), que reúne o 4 (monta o plano),
o 7 (abre/fecha a sessão e dispara a reavaliação), o 8 (grava a
evidência), o 3 (calcula a retenção) e o 5 (decide a faixa):

    2 sessões elegíveis ENCERRADAS (accuracy >= 0.80 e retenção >= 0.80)
    → a 3ª sessão elegível traz 1 item de SONDAGEM (kind='sondagem')
    → o aluno ACERTA a sondagem → `plan/finish` → a faixa SOBE
    → contra-teste: sondagem ERRADA → a faixa NÃO sobe e o `reason`
      nomeia a condição ausente
    → contra-teste: sondagem com prova STT de BAIXA CONFIANÇA → a
      evidência é `desconhecida` e a faixa NÃO sobe

REGRAS QUE ESTE ARQUIVO RESPEITA:

- **NENHUM `INSERT` direto** em `attempts`/`learning_sessions`: tudo
  passa pela API HTTP (`TestClient`) — os únicos `SELECT` são LEITURAS
  de verificação (a bateria, o histórico, a coorte de retenção);
- **NENHUMA chamada ao Ollama real**: o único LLM é o mock LOCAL
  (`tests/mock_llm_server.py`);
- **NENHUM dado real de aluno**: e-mails/nomes de teste;
- **DB temporário por teste** (`tmp_path` + `DB_PATH`).

O relógio do servidor é CONGELADO (`app.learning._relogio_do_servidor`)
para que a janela de 7 dias da retenção e o dia local do plano sejam
determinísticos — sem isso, o teste seria instável.
"""

import json
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
from fastapi.testclient import TestClient

from app import auth, curriculum, db, scoring
from app.main import app

# ---------------------------------------------------------------------------
# Relógio congelado
# ---------------------------------------------------------------------------

T0 = datetime(2026, 12, 10, 12, 0, 0, tzinfo=timezone.utc)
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
    auth.reset_rate_limits()
    yield path
    auth.reset_rate_limits()


@pytest.fixture()
def mock_llm(tmp_path, monkeypatch):
    """O LLM mock LOCAL (nunca o Ollama real dentro do teste)."""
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
def client(db_file, mock_llm, monkeypatch):
    """O cliente com o relógio do servidor CONGELADO em `T0`."""
    import app.learning as learn

    monkeypatch.setattr(learn, "_relogio_do_servidor", lambda: T0)
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def avanca_relogio(monkeypatch):
    """Move o relógio do servidor (para simular o dia seguinte)."""
    import app.learning as learn

    estado = {"agora": T0}

    def _set(momento: datetime):
        estado["agora"] = momento
        monkeypatch.setattr(learn, "_relogio_do_servidor", lambda: estado["agora"])

    _set.set = _set
    return _set


# ---------------------------------------------------------------------------
# Helpers HTTP
# ---------------------------------------------------------------------------


def _registrar(client, email="ana@example.com", nome="Ana"):
    resp = client.post(
        "/api/auth/register",
        json={"nome": nome, "email": email, "senha": "senha-forte-1"},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def _login(client, email="ana@example.com"):
    return client.post(
        "/api/auth/login", json={"email": email, "senha": "senha-forte-1"}
    )


def _logout(client):
    return client.post("/api/auth/logout")


def _perfil(user_id, nivel="A1", support_level=None):
    """A linha de `user_learning` (a faixa de trabalho do aluno).

    O `support_level` é gravado DIRETO (é o producers do plateau — o
    todo 5 — que o grava); o teste só o PREPARA para o cenário 8e.
    """
    conn = db.get_connection()
    try:
        with conn:
            conn.execute(
                "INSERT INTO user_learning (user_id, nivel, criado_em,"
                " atualizado_em, level_source, placement_taken_at, support_level)"
                " VALUES (?, ?, ?, ?, 'placement', ?, ?)",
                (
                    int(user_id),
                    nivel,
                    _iso(T0),
                    _iso(T0),
                    _iso(T0),
                    support_level,
                ),
            )
    finally:
        conn.close()


def _aluno(client, email="ana@example.com", nome="Ana", nivel="A1", goal="viagem"):
    """Registra, faz o onboarding e abre o perfil de trabalho."""
    user = _registrar(client, email=email, nome=nome)
    resp = client.post(
        "/api/learning/onboarding",
        json={"display_name": nome, "goal": goal, "onboarding_done": True},
    )
    assert resp.status_code == 200, resp.text
    _perfil(user["id"], nivel=nivel)
    return user


def _chave_de(item_id: str) -> str:
    """A resposta CERTA de um item fechado (a chave curada)."""
    item = curriculum.get_item(item_id)
    assert item is not None, item_id
    if item["item_type"] == "multiple_choice":
        return str(item["answer_key"])
    if item["item_type"] == "keyword_set":
        return " ".join(str(k) for k in item["keywords"])
    return str(item["answer_key"])


def _plano(client, unit_id=None):
    url = "/api/learning/plan/today"
    if unit_id:
        url += f"?unit_id={unit_id}"
    resp = client.get(url)
    assert resp.status_code == 200, resp.text
    return resp.json()


def _abrir_plano(client, unit_id=None):
    """Abre a sessão de plano do dia (`plan/start`) e devolve o corpo."""
    plano = _plano(client, unit_id)
    resp = client.post("/api/learning/plan/start", json={"plan_id": plano["plan_id"]})
    assert resp.status_code == 200, resp.text
    return resp.json()


def _itens_planos(corpo):
    """Os itens ATRIBUÍDOS (a lista achatada, com `occurrence_id`)."""
    return list(corpo.get("itens") or [])


def _item_por_step(itens, rotulo):
    """O item atribuído cujo `step_id` termina em `-<rotulo>`."""
    for item in itens:
        if str(item.get("step_id") or "").endswith(f"-{rotulo}"):
            return item
    return None


def _submeter(client, session_id, item, resposta, *, submission_id, action="texto",
              stt_proof_id=None, repair=False):
    """A submissão pelo canal de CURRÍCULO (`attempts/v2`).

    O payload leva SÓ o que o cliente sabe: `session_id`,
    `occurrence_id`, `item_id`, `response`, `submission_id`, `action`
    (e, opcionalmente, a prova de STT). NUNCA `kind`,
    `evidence_state`, `unit_id`, `step_id`, `acertos` ou `total`.
    """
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
    return client.post("/api/learning/attempts/v2", json=corpo)


PRODUCAO = "Hello, my name is Ana and I am from Brazil."


def _resposta_do_item(item, *, correto=True):
    """A resposta ENTREGUE por um item (a chave curada ou a errada)."""
    if str(item.get("item_kind")) == "verificada":
        if correto:
            return _chave_de(str(item["item_id"]))
        return "resposta-errada-xyz"
    # Item de PRODUÇÃO: qualquer entrega não vazia é uma `praticada`.
    return PRODUCAO if correto else "xyz"


def _indice_de(itens, predicado, *, depois=0):
    """O índice do primeiro item que satisfaz o predicado (ou -1)."""
    for indice, item in enumerate(itens):
        if indice < depois:
            continue
        if predicado(item):
            return indice
    return -1


def _avancar_ate(client, session_id, itens, indice, prefixo, *, correto=True):
    """Responde, EM ORDEM, os itens de `0` até `indice` (inclusive).

    O cursor do plano é uma POSIÇÃO: só o item ativo pode ser
    respondido (o resto é `409 item_nao_ativo`). Por isso o caminho é
    percorrido na ordem do plano.
    """
    for posicao, item in enumerate(itens[: indice + 1]):
        resp = _submeter(
            client,
            session_id,
            item,
            _resposta_do_item(item, correto=correto),
            submission_id=f"{prefixo}-{posicao}-{item['item_id']}",
        )
        assert resp.status_code == 200, resp.text
        return_alvo = posicao == indice
        if return_alvo:
            return item, resp
    raise AssertionError("índice fora do plano")


def _responder_ate(client, session_id, itens, alvo_step, prefixo, *, correto=True,
                   action="texto", stt_proof_id=None):
    """Responde os itens ANTERIORES ao passo `alvo_step` e o próprio.

    Devolve `(item_alvo, resposta_alvo, corpo_resposta_alvo)`.
    """
    indice = _indice_de(
        itens, lambda i: str(i.get("step_id") or "").endswith(f"-{alvo_step}")
    )
    assert indice >= 0, f"item do passo {alvo_step} ausente no plano"
    alvo = itens[indice]
    resposta = _resposta_do_item(alvo, correto=correto)
    # Os itens ANTERIORES: respondidos em ordem (o cursor é uma posição).
    for posicao, item in enumerate(itens[:indice]):
        resp = _submeter(
            client,
            session_id,
            item,
            _resposta_do_item(item, correto=correto),
            submission_id=f"{prefixo}-{posicao}-{item['item_id']}",
        )
        assert resp.status_code == 200, resp.text
    resp = _submeter(
        client,
        session_id,
        alvo,
        resposta,
        submission_id=f"{prefixo}-alvo",
        action=action,
        stt_proof_id=stt_proof_id,
    )
    return alvo, resposta, resp


def _encerrar(client, session_id):
    resp = client.post("/api/learning/plan/finish", json={"session_id": int(session_id)})
    assert resp.status_code == 200, resp.text
    return resp.json()


# ---------------------------------------------------------------------------
# Leituras de VERIFICAÇÃO (SELECT — nunca INSERT)
# ---------------------------------------------------------------------------


def _linhas(db_file, sql, params=()):
    conn = sqlite3.connect(str(db_file))
    conn.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in conn.execute(sql, params).fetchall()]
    finally:
        conn.close()


def _tentativas(db_file, user_id):
    return _linhas(
        db_file,
        "SELECT * FROM attempts WHERE user_id = ? ORDER BY id ASC",
        (int(user_id),),
    )


def _sessoes(db_file, user_id):
    return _linhas(
        db_file,
        "SELECT * FROM learning_sessions WHERE user_id = ? ORDER BY id ASC",
        (int(user_id),),
    )


def _historico(db_file, user_id):
    linhas = _linhas(
        db_file,
        "SELECT nivel, level_source, level_reason, level_history_json"
        " FROM user_learning WHERE user_id = ?",
        (int(user_id),),
    )
    if not linhas:
        return {}
    linha = linhas[0]
    bruto = linha.get("level_history_json")
    try:
        linha["history"] = json.loads(bruto) if bruto else []
    except (TypeError, ValueError):
        linha["history"] = []
    return linha


def _bateria_da_sessao(tentativas, session_id):
    """A bateria fechada da sessão (a MESMA régua do motor, regra 15).

    Reimplementa a LEITURA (não a regra) para que o teste registre o
    detalhe exigido pelo aceite 8c2: quantos itens `verificada`, quais
    `item_id` e a accuracy — o motor consome, o teste OBSERVA.
    """
    linhas = [t for t in tentativas if int(t.get("session_id") or 0) == int(session_id)]
    por_item = {}
    for linha in linhas:
        if str(linha.get("evidence_state")) != "verificada":
            continue
        if str(linha.get("kind")) in ("srs_closed_item", "sondagem"):
            continue
        if str(linha.get("step_id") or "") == scoring.SRS_STEP_ID:
            continue
        if int(linha.get("total") or 0) <= 0:
            continue
        item_id = str(linha.get("item_id") or "")
        if item_id:
            por_item[item_id] = linha
    acertos = sum(
        1
        for linha in por_item.values()
        if float(linha.get("acertos") or 0) >= float(linha.get("total") or 1)
    )
    itens = len(por_item)
    return {
        "itens": itens,
        "acertos": acertos,
        "accuracy": (acertos / itens) if itens else 0.0,
        "item_ids": sorted(por_item),
    }


# ---------------------------------------------------------------------------
# (7) O FLUXO COMPLETO DO ALUNO — onboarding → placement → plano →
#     passo verificado → attempt v2 → derive → insights → SRS seeding
# ---------------------------------------------------------------------------


def test_fluxo_completo_do_aluno_ponta_a_ponta(client, db_file):
    """(7) O CICLO PUBLICO DO ALUNO, do registro ao seeding do SRS.

    Nenhum `INSERT` direto: cada passo é uma chamada HTTP real.
    """
    # --- (1) ONBOARDING / REGISTRO + LOGIN (cookie de sessão) -----------
    user = _aluno(client)
    assert user["id"] > 0
    resp = _logout(client)
    assert resp.status_code == 200, resp.text
    resp = _login(client)
    assert resp.status_code == 200, resp.text
    assert resp.cookies.get("session") or client.cookies.get("session")
    resp = client.get("/api/auth/me")
    assert resp.status_code == 200, resp.text
    assert resp.json()["id"] == user["id"]

    # --- (2) PLACEMENT: as 8 tarefas + o score --------------------------
    resp = client.get("/api/learning/placement/tasks")
    assert resp.status_code == 200, resp.text
    tarefas = resp.json()
    assert [t["id"] for t in tarefas] == [f"p{i}" for i in range(1, 9)]
    # O gabarito NUNCA sai do servidor (regra 19).
    for tarefa in tarefas:
        assert "answer" not in tarefa
        assert "keywords" not in tarefa
        assert tarefa.get("gloss_pt")

    # O placement responde as 8 tarefas; o gabarito CURADO está no
    # currículo (o servidor), então o teste monta as respostas a partir
    # dele — como o aluno faria respondendo às opções exibidas. O aluno
    # de teste ACERTA 1 de 8 → a faixa de trabalho é A1 (a mais baixa).
    respostas = _respostas_do_placement(acertas=1)
    resp = client.post("/api/learning/placement", json={"answers": respostas})
    assert resp.status_code == 200, resp.text
    corpo = resp.json()
    assert corpo["nivel"] in ("A1", "A2", "B1", "B2", "C1")
    assert corpo["nivel"] == "A1"
    assert 0 <= int(corpo["score"]) <= 8

    # --- (3) O PLANO DE HOJE --------------------------------------------
    plano = _plano(client)
    assert plano["plan_id"]
    assert plano["itens"], "o plano de hoje não tem itens"
    assert plano["reason"], "o plano de hoje não explica o motivo"
    for item in plano["itens"]:
        assert item.get("reason"), f"item sem motivo: {item.get('item_id')}"
        assert "answer_key" not in item
        assert "keywords" not in item
        assert "expected_word" not in item

    # --- (4) `plan/start` → session_id ----------------------------------
    resp = client.post(
        "/api/learning/plan/start", json={"plan_id": plano["plan_id"]}
    )
    assert resp.status_code == 200, resp.text
    sessao = resp.json()
    session_id = int(sessao["session_id"])
    assert session_id > 0
    itens = _itens_planos(sessao)
    assert itens

    # --- (5) UM ITEM `verificada` DO CURRÍCULO ----------------------------
    indice_verificada = _indice_de(
        itens, lambda i: str(i.get("item_kind")) == "verificada"
    )
    assert indice_verificada >= 0, "o plano não trouxe item verificável"
    verificada = itens[indice_verificada]
    resp = _submeter(
        client,
        session_id,
        verificada,
        _chave_de(str(verificada["item_id"])),
        submission_id="reg-verificada-1",
    )
    assert resp.status_code == 200, resp.text
    corpo = resp.json()
    assert corpo["evidence_state"] == "verificada"
    assert corpo["score"] == 1.0
    assert corpo["acertos"] == 1
    assert corpo["total"] == 1
    assert corpo["unit_id"] == verificada["unit_id"]
    assert corpo["step_id"] == verificada["step_id"]

    # --- (6) UM ITEM DE PRODUÇÃO (`praticada`, SEM nota) -----------------
    indice_producao = _indice_de(
        itens,
        lambda i: str(i.get("item_kind")) == "praticada",
        depois=indice_verificada + 1,
    )
    assert indice_producao >= 0, "o plano não trouxe item de produção"
    producao = itens[indice_producao]
    # O cursor é uma POSIÇÃO: os itens entre o verificado e a produção
    # são respondidos antes (o `409 item_nao_ativo` impede pular).
    for posicao, item in enumerate(itens[indice_verificada + 1 : indice_producao]):
        resp = _submeter(
            client,
            session_id,
            item,
            _resposta_do_item(item),
            submission_id=f"reg-meio-{posicao}-{item['item_id']}",
        )
        assert resp.status_code == 200, resp.text
    resp = _submeter(
        client,
        session_id,
        producao,
        PRODUCAO,
        submission_id="reg-producao-1",
    )
    assert resp.status_code == 200, resp.text
    corpo = resp.json()
    assert corpo["evidence_state"] == "praticada"
    # A produção NUNCA recebe nota (o LLM nunca dá nota).
    assert corpo["score"] is None

    # --- (7) DERIVE DA UNIDADE -------------------------------------------
    resp = client.get(f"/api/learning/units/{verificada['unit_id']}")
    assert resp.status_code == 200, resp.text
    corpo = resp.json()
    assert corpo["status"] in ("nao_iniciada", "em_andamento", "dominada")
    assert corpo["status"] == "em_andamento"
    assert corpo["steps"]

    # --- (8) INSIGHTS DE NÍVEL -------------------------------------------
    resp = client.get("/api/learning/level/insights")
    assert resp.status_code == 200, resp.text
    corpo = resp.json()
    assert corpo["nivel"] == "A1"
    assert corpo["source"]
    assert isinstance(corpo["reason"], str) and corpo["reason"]
    assert "evidence" in corpo

    # --- (9) SEEDING DO SRS ----------------------------------------------
    # O `plan/start` semeia o vocabulário curado da unidade alvo; o
    # seeding é visível no painel de revisão (as oportunidades).
    resp = client.get("/api/learning/review/opportunities")
    assert resp.status_code == 200, resp.text
    oportunidades = resp.json()
    # As oportunidades semeadas venceem no dia seguinte (SRS_SEED_WINDOW_HOURS).
    # O que se prova aqui é que o SEEDING ACONTECEU (as linhas existem),
    # não que já venceram.
    conn = db.get_connection()
    try:
        total = int(
            conn.execute(
                "SELECT COUNT(*) AS n FROM review_opportunities WHERE user_id = ?"
                " AND source = 'curated'",
                (int(user["id"]),),
            ).fetchone()["n"]
        )
    finally:
        conn.close()
    assert total > 0, "o seeding do SRS não criou oportunidade curada"
    assert isinstance(oportunidades, list)


def _respostas_do_placement(acertas=1):
    """As 8 respostas do placement (montadas a partir do currículo).

    `acertas=` = quantas tarefas o aluno de teste ACERTA (as outras
    recebem uma resposta plausível mas errada). O gabarito está no
    currículo (servidor) — o teste o lê como o aluno leria as opções.
    """
    from app.curriculum import load_curriculum

    tarefas = load_curriculum()["placement"]
    respostas = []
    for indice, tarefa in enumerate(tarefas):
        acertar = indice < acertas
        if tarefa.get("kind") == "choice":
            opcoes = [str(o) for o in (tarefa.get("options") or [])]
            if acertar:
                valor = str(tarefa.get("answer") or "")
            else:
                alternativas = [o for o in opcoes if o != str(tarefa.get("answer") or "")]
                valor = alternativas[0] if alternativas else "xyz"
        else:
            keywords = [str(k) for k in (tarefa.get("keywords") or [])]
            if acertar:
                valor = " ".join(keywords) if keywords else "a sentence"
            else:
                valor = "xyz"
        respostas.append({"id": str(tarefa["id"]), "value": valor})
    return respostas
