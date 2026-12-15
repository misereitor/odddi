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

import io
import json
import math
import sqlite3
import sys
import wave
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
from fastapi.testclient import TestClient

from app import auth, curriculum, db, scoring
from app import stt as stt_module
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


def _chave_da_ocorrencia(item: dict) -> str:
    """A resposta CERTA de um item ATRIBUÍDO (com a sua VARIANTE).

    A variante `curta` (a exigência reduzida do plateau) troca a chave
    pela PALAVRA curta da unidade — a chave que a OCORRÊNCIA congela
    (é ela que o servidor avalia). A chave vem do MESMO módulo do
    servidor (`app/plan.py`), que é a fonte da verdade do currículo;
    a API pública NUNCA a expõe (a leitura aqui é do lado do
    servidor, como o currículo é a fonte única).
    """
    if str(item.get("variante") or "") == "curta":
        from app import plan as plan_module

        indice = plan_module._indice_do_item(str(item.get("item_id") or ""))
        return str(
            plan_module._chave_curta(str(item.get("unit_id") or ""), indice)
        )
    return _chave_de(str(item["item_id"]))


def _plano(client, unit_id=None):
    url = "/api/learning/plan/today"
    if unit_id:
        url += f"?unit_id={unit_id}"
    resp = client.get(url)
    assert resp.status_code == 200, resp.text
    return resp.json()


def _abrir_plano(client, unit_id=None):
    """Abre a sessão de plano do dia (`plan/start`) e devolve o corpo.

    O `unit_id` vai no CORPO do `plan/start`: é ele que faz o servidor
    recalcular o plano do dia com aquela unidade como a tarefa `new` —
    sem ele, o `plan_id` do GET (`?unit_id=...`) não bate com o plano
    recalculado e o `plan/start` devolve `409 plano_desatualizado`.
    """
    plano = _plano(client, unit_id)
    corpo = {"plan_id": plano["plan_id"]}
    if unit_id:
        corpo["unit_id"] = unit_id
    resp = client.post("/api/learning/plan/start", json=corpo)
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
            return _chave_da_ocorrencia(item)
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


def _detalhes_da_tentativa(db_file, user_id, submission_id):
    """O `details_json` da tentativa (os MARCADORES normativos).

    É a LEITURA que prova QUAL CAMINHO a evidência percorreu:
    `confidence_low` (P6 — baixa confiança), `edited` (P4 — texto
    editado) e `origin` (a prova íntegra = fala).
    """
    linhas = _linhas(
        db_file,
        "SELECT details_json FROM attempts WHERE user_id = ? AND submission_id = ?",
        (int(user_id), str(submission_id)),
    )
    if not linhas:
        return {}
    bruto = linhas[0].get("details_json")
    try:
        detalhes = json.loads(bruto) if bruto else {}
    except (TypeError, ValueError):
        return {}
    return detalhes if isinstance(detalhes, dict) else {}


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
        _chave_da_ocorrencia(verificada),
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


# ---------------------------------------------------------------------------
# A CADEIA PÚBLICA DA FAIXA (autorização → oferta → promoção)
# ---------------------------------------------------------------------------
#
# O cenário tem TRÊS ATOS e é percorrido SEMPRE por HTTP:
#
#   ATO 1 (a autorização): 2 sessões elegíveis ENCERRADAS com
#         accuracy >= 0.80 E retenção 7d >= 0.80;
#   ATO 2 (a oferta): a 3ª sessão elegível, montada pelo `plan/start`,
#         traz 1 item de SONDAGEM (`kind='sondagem'`) da faixa seguinte;
#   ATO 3 (a promoção): o aluno ACERTA a sondagem → `plan/finish` →
#         a faixa SOBE, com `reason` não vazio e `level_history_json`
#         com 1 entrada.
#
# E os CONTRA-TESTES (8c e 8c1), com a MESMA janela de autorização:
#   (8c)   sondagem ERRADA → a faixa NÃO sobe, o `reason` nomeia a
#          condição ausente e a sessão CONTINUA elegível;
#   (8c1)  sondagem com RESPOSTA CERTA mas prova STT de BAIXA
#          CONFIANÇA → evidência `desconhecida` (com `score=1.0`) →
#          a faixa NÃO sobe e o `reason` nomeia "sondagem não verificada".
#
# O teste NUNCA apaga uma condição para ficar verde: quando o motor
# atual não implementa um efeito, a LIMITACAO é documentada de forma
# explícita e rastreável (ver `test_ajuste_do_plateau_manifesta_nos_dois_destinos`).


# O número de palavras curadas da unidade alvo — o seeding do SRS
# (todo 11) cria UMA oportunidade por palavra (a coorte da retenção).
_PALAVRAS_NA_UNIDADE = 12


def _sessao_elegivel(client, db_file, user_id, prefixo, *, momento, avanca_relogio,
                     band="A1", alvo_unidade=None):
    """Roda UMA sessão elegível (bateria fechada) e a ENCERRA.

    Devolve `(session_id, bateria)` — a bateria é a MEDIDA (regra 15):
    quantos itens `verificada`, quais `item_id` e a accuracy.
    """
    avanca_relogio(momento)
    sessao = _abrir_plano(client)
    session_id = int(sessao["session_id"])
    itens = _itens_planos(sessao)
    # A sessão precisa de >= BAND_MIN_VERIFIED_ITEMS (3) itens
    # `verificada` DISTINTOS da faixa atual para fechar a bateria.
    respondidos = []
    for posicao, item in enumerate(itens):
        if str(item.get("item_kind")) != "verificada":
            continue
        resp = _submeter(
            client,
            session_id,
            item,
            _chave_da_ocorrencia(item),
            submission_id=f"{prefixo}-{posicao}-{item['item_id']}",
        )
        assert resp.status_code == 200, resp.text
        respondidos.append(item)
        if len(respondidos) >= scoring.BAND_MIN_VERIFIED_ITEMS:
            break
    _encerrar(client, session_id)
    bateria = _bateria_da_sessao(_tentativas(db_file, user_id), session_id)
    return session_id, bateria


def _responder_srs(client, opportunity, *, correta=True):
    """Responde uma oportunidade de revisão pelo CANAL EXTRA (autoteste).

    O autoteste (canal `revisado`) compara a resposta do aluno com a
    tradução CURADA e grava a evidência `verificada` — é o que move o
    NUMERADOR da retenção (regra 10). O payload leva `response` +
    `opportunity_id` (sem `session_id` = canal extra, que não avança
    o cursor do plano).
    """
    if correta:
        resposta = opportunity["pt_esperada"]
    else:
        resposta = "xyz-xyz"
    resp = client.post(
        f"/api/vocab/{opportunity['vocab_id']}/review",
        json={"response": resposta, "opportunity_id": opportunity["opportunity_id"]},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def _oportunidades_vencidas(client, db_file, user_id):
    """As oportunidades curadas VENCIDAS (com a tradução curada).

    A tradução curada é lida do CURRÍCULO (o servidor), como o aluno
    a veria — o gabarito nunca sai da API.
    """
    agora = datetime.now(timezone.utc)
    linhas = _linhas(
        db_file,
        "SELECT o.id AS opportunity_id, o.vocab_id, o.unit_id, o.review_due_at,"
        " v.en AS en, v.pt AS pt FROM review_opportunities o"
        " JOIN vocab v ON v.id = o.vocab_id AND v.user_id = o.user_id"
        " WHERE o.user_id = ? AND o.source = 'curated' AND o.status = 'pendente'"
        " ORDER BY o.review_due_at ASC, o.id ASC",
        (int(user_id),),
    )
    saida = []
    for linha in linhas:
        vencimento = datetime.fromisoformat(str(linha["review_due_at"]))
        if vencimento.tzinfo is None:
            vencimento = vencimento.replace(tzinfo=timezone.utc)
        if vencimento > agora:
            continue
        saida.append(
            {
                "opportunity_id": int(linha["opportunity_id"]),
                "vocab_id": int(linha["vocab_id"]),
                "en": str(linha["en"]),
                "pt_esperada": str(linha["pt"]),
                "unit_id": str(linha["unit_id"]),
            }
        )
    return saida


def _criar_aluno_com_srs(client, db_file, email="ana@example.com"):
    """Aluno com o seeding do SRS já feito (o `plan/start` semeia)."""
    user = _aluno(client, email=email)
    sessao = _abrir_plano(client)
    _encerrar(client, int(sessao["session_id"]))
    return user


def _aquecer_retencao(client, db_file, user_id, avanca_relogio, *, momento):
    """Faz a retenção 7d chegar a >= 0.80 (a janela de oferta exige).

    O seeding do SRS vence em `now + 24h`; as oportunidades respondidas
    pelo canal EXTRA (autoteste) contam no NUMERADOR da coorte
    (regra 10) e a sucessora nasce FORA da janela (regra 13) — então o
    denominador não infla.
    """
    avanca_relogio(momento)
    vencidas = _oportunidades_vencidas(client, db_file, user_id)
    assert vencidas, "nenhuma oportunidade curada vencida para aquecer a retenção"
    # Responde TODAS as vencidas corretamente (a retenção = 1.0).
    for oportunidade in vencidas:
        _responder_srs(client, oportunidade, correta=True)
    return len(vencidas)


def _insights(client):
    resp = client.get("/api/learning/level/insights")
    assert resp.status_code == 200, resp.text
    return resp.json()


def _cenario_da_cadeia(client, db_file, avanca_relogio, *, email="ana@example.com",
                        sondagem="correta"):
    """Monta o ATO 1 (autorização) e devolve o estado pronto pro ATO 2.

    Devolve `(user, sessoes, baterias)`.

    A janela de OFERTA (regra 9 (A)) = as 2 sessões elegíveis
    ENCERRADAS **mais ANTIGAS** com accuracy >= 0.80 E retenção >= 0.80,
    lidas no instante da montagem. Por isso o teste:
      1. roda a sessão 1 (dia 1) e a sessão 2 (dia 2) — a bateria
         FECHADA (3 itens `verificada` da faixa atual) em ambas;
      2. no dia 3, aquece a retenção (as oportunidades curadas que
         venceram são respondidas pelo autoteste — o canal `revisado`);
      3. no dia 4, monta a 3ª sessão elegível — a que deve trazer a
         SONDAGEM.
    """
    user = _criar_aluno_com_srs(client, db_file, email=email)
    user_id = user["id"]

    sessoes = []
    baterias = []
    # --- ATO 1: as DUAS sessões elegíveis que AUTORIZAM a sondagem -------
    for indice, dia in enumerate((T0, T0 + DIA)):
        session_id, bateria = _sessao_elegivel(
            client,
            db_file,
            user_id,
            prefixo=f"ato1-{indice}",
            momento=dia,
            avanca_relogio=avanca_relogio,
        )
        sessoes.append(session_id)
        baterias.append(bateria)

    # A retenção 7d >= 0.80 é lida no instante da MONTAGEM do 3º plano.
    # As oportunidades semeadas vencem 24h depois do seeding.
    _aquecer_retencao(
        client,
        db_file,
        user_id,
        avanca_relogio,
        momento=T0 + DIA + timedelta(hours=25),
    )
    retencao = scoring.retention_7d(user_id, T0 + DIA + timedelta(hours=25))
    return user, sessoes, baterias, retencao


def test_cadeia_publica_da_faixa_autorizacao_oferta_promocao(
    client, db_file, avanca_relogio
):
    """(8a)/(8b)/(8c2) A CADEIA PÚBLICA: 2 sessões → sondagem → PROMOÇÃO.

    Percorre a cadeia INTEIRA por HTTP (nenhum `INSERT` direto em
    `attempts`/`learning_sessions`).
    """
    user, sessoes, baterias, retencao = _cenario_da_cadeia(
        client, db_file, avanca_relogio
    )
    user_id = user["id"]

    # --- (8a) AS DUAS SESSÕES ELEGÍVEIS ENCERRADAS ------------------------
    assert len(sessoes) == 2
    for indice, bateria in enumerate(baterias):
        assert bateria["itens"] >= scoring.BAND_MIN_VERIFIED_ITEMS, (
            f"sessão {indice} não fechou a bateria: {bateria}"
        )
        assert bateria["accuracy"] >= 0.80, f"sessão {indice} abaixo de 0.80: {bateria}"
    # A retenção 7d (a OUTRA condição da janela de oferta) — >= 0.80.
    assert retencao["rate"] is not None, f"retenção sem denominador: {retencao}"
    assert retencao["rate"] >= 0.80, f"retenção abaixo de 0.80: {retencao}"

    # As 2 sessões estão ENCERRADAS (a elegibilidade exige o status).
    for session_id in sessoes:
        linha = next(
            s for s in _sessoes(db_file, user_id) if int(s["id"]) == int(session_id)
        )
        assert str(linha["status"]) == "encerrada"

    # --- (8a) A 3ª SESSÃO, montada pelo `plan/start`, traz a SONDAGEM -----
    avanca_relogio(T0 + DIA + timedelta(hours=26))
    sessao = _abrir_plano(client)
    session_id = int(sessao["session_id"])
    itens = _itens_planos(sessao)
    sondagens = [i for i in itens if str(i.get("kind")) == "sondagem"]
    assert len(sondagens) == 1, (
        f"a 3ª sessão elegível não trouxe exatamente 1 item de sondagem: "
        f"{[i.get('kind') for i in itens]}"
    )
    sondagem = sondagens[0]
    # A sondagem é da FAIXA SEGUINTE (não da atual).
    assert str(sondagem["unit_id"]).startswith("A2-"), sondagem["unit_id"]
    assert str(sondagem["step_id"]).endswith("-s1")

    # --- (8c2) A BATERIA INTEIRA DA 3ª SESSÃO ---------------------------
    # Registrar SÓ o acerto da sondagem NÃO demonstra a janela corrigida
    # (que é a da BATERIA): o teste registra quantos `verificada`, quais
    # `item_id` e a accuracy — ANTES de responder a sondagem.
    bateria_3a = _bateria_da_sessao(_tentativas(db_file, user_id), session_id)
    assert bateria_3a["itens"] == 0, (
        "a bateria foi lida ANTES de responder os itens da 3ª sessão"
    )

    # A 3ª sessão precisa fechar a bateria (3 itens `verificada` da faixa
    # ATUAL) para ser elegível — a sondagem é avaliada À PARTE e NUNCA
    # entra na bateria (regra 15).
    respondidos = []
    for posicao, item in enumerate(itens):
        if str(item.get("kind")) == "sondagem":
            continue
        if str(item.get("item_kind")) != "verificada":
            continue
        resp = _submeter(
            client,
            session_id,
            item,
            _chave_da_ocorrencia(item),
            submission_id=f"ato2-{posicao}-{item['item_id']}",
        )
        assert resp.status_code == 200, resp.text
        respondidos.append(item)
        if len(respondidos) >= scoring.BAND_MIN_VERIFIED_ITEMS:
            break

    # A BATERIA INTEIRA da 3ª sessão (o detalhe exigido pelo 8c2).
    bateria_3a = _bateria_da_sessao(_tentativas(db_file, user_id), session_id)
    assert bateria_3a["itens"] >= scoring.BAND_MIN_VERIFIED_ITEMS, (
        f"a 3ª sessão não fechou a bateria: {bateria_3a}"
    )
    assert bateria_3a["accuracy"] >= 0.80, f"bateria da 3ª sessão fraca: {bateria_3a}"
    assert len(bateria_3a["item_ids"]) == len(set(bateria_3a["item_ids"]))
    assert all(str(i).startswith("A1-") for i in bateria_3a["item_ids"]), (
        f"a bateria tem item de fora da faixa atual: {bateria_3a['item_ids']}"
    )

    # --- (8b) O ALUNO ACERTA A SONDAGEM ----------------------------------
    indice_sondagem = itens.index(sondagem)
    # O cursor é uma POSIÇÃO: os itens entre a última respondida e a
    # sondagem são respondidos antes (senão: 409 `item_nao_ativo`).
    for posicao, item in enumerate(itens):
        if posicao >= indice_sondagem:
            break
        if any(item is r for r in respondidos):
            continue
        resp = _submeter(
            client,
            session_id,
            item,
            _resposta_do_item(item),
            submission_id=f"ato2-meio-{posicao}-{item['item_id']}",
        )
        assert resp.status_code == 200, resp.text

    resp = _submeter(
        client,
        session_id,
        sondagem,
        _chave_da_ocorrencia(sondagem),
        submission_id="ato3-sondagem-correta",
    )
    assert resp.status_code == 200, resp.text
    corpo = resp.json()
    assert corpo["evidence_state"] == "verificada", corpo
    assert corpo["score"] == 1.0, corpo
    assert corpo["unit_id"] == sondagem["unit_id"]

    # --- (8b) `plan/finish` → A FAIXA SOBE -------------------------------
    _encerrar(client, session_id)
    insights = _insights(client)
    assert insights["nivel"] == "A2", (
        f"a faixa não subiu para A2: {insights['nivel']} — {insights['reason']}"
    )
    assert insights["reason"], "o `reason` da promoção está vazio"
    assert "promovid" in insights["reason"].lower() or "A2" in insights["reason"]
    assert insights["source"] == "adaptive"

    # O `level_history_json` tem 1 entrada (a promoção).
    perfil = _historico(db_file, user_id)
    assert len(perfil["history"]) == 1, f"histórico com {len(perfil['history'])} entradas"
    entrada = perfil["history"][0]
    assert entrada["from"] == "A1"
    assert entrada["to"] == "A2"
    assert entrada["reason"]


def _ate_ate_a_sondagem(client, session_id, itens, sondagem, prefixo, *, respondidos):
    """Avança o cursor até a sondagem (respondendo o que falta)."""
    indice_sondagem = itens.index(sondagem)
    for posicao, item in enumerate(itens[:indice_sondagem]):
        if any(item is r for r in respondidos):
            continue
        resp = _submeter(
            client,
            session_id,
            item,
            _resposta_do_item(item),
            submission_id=f"{prefixo}-meio-{posicao}-{item['item_id']}",
        )
        assert resp.status_code == 200, resp.text


def _responder_ate_a_sondagem(client, db_file, user_id, avanca_relogio, *, email,
                              resposta_da_sondagem, stt_proof_id=None, action="texto"):
    """Roda o cenário até a sondagem da 3ª sessão e a RESPONDE.

    `resposta_da_sondagem` = a resposta entregue (a chave curada para
    o acerto; qualquer outra coisa para o erro). Devolve
    `(session_id, bateria, corpo_da_resposta)`.
    """
    user, sessoes, baterias, retencao = _cenario_da_cadeia(
        client, db_file, avanca_relogio, email=email
    )
    user_id = user["id"]
    assert retencao["rate"] is not None and retencao["rate"] >= 0.80

    avanca_relogio(T0 + DIA + timedelta(hours=26))
    sessao = _abrir_plano(client)
    session_id = int(sessao["session_id"])
    itens = _itens_planos(sessao)
    sondagens = [i for i in itens if str(i.get("kind")) == "sondagem"]
    assert len(sondagens) == 1, f"sem sondagem na 3ª sessão: {sessao}"
    sondagem = sondagens[0]

    # A bateria da 3ª sessão (3 itens `verificada` da faixa ATUAL).
    respondidos = []
    for posicao, item in enumerate(itens):
        if str(item.get("kind")) == "sondagem":
            continue
        if str(item.get("item_kind")) != "verificada":
            continue
        resp = _submeter(
            client,
            session_id,
            item,
            _chave_da_ocorrencia(item),
            submission_id=f"ct-{posicao}-{item['item_id']}",
        )
        assert resp.status_code == 200, resp.text
        respondidos.append(item)
        if len(respondidos) >= scoring.BAND_MIN_VERIFIED_ITEMS:
            break
    bateria = _bateria_da_sessao(_tentativas(db_file, user_id), session_id)
    assert bateria["itens"] >= scoring.BAND_MIN_VERIFIED_ITEMS, bateria

    _ate_ate_a_sondagem(
        client, session_id, itens, sondagem, "ct", respondidos=respondidos
    )

    resp = _submeter(
        client,
        session_id,
        sondagem,
        resposta_da_sondagem,
        submission_id="ct-sondagem",
        action=action,
        stt_proof_id=stt_proof_id,
    )
    assert resp.status_code == 200, resp.text
    return user, session_id, bateria, resp.json()


def test_cadeia_contra_teste_sondagem_errada_nao_promove(
    client, db_file, avanca_relogio
):
    """(8c) CONTRA-TESTE: a sondagem ERRADA → a faixa NÃO sobe.

    A MESMA janela de autorização (2 sessões elegíveis com accuracy
    >= 0.80 e retenção >= 0.80), mas a sondagem é respondida ERRADA:
    a faixa NÃO sobe, o `reason` NOMEIA a condição ausente e a sessão
    CONTINUA elegível (a sondagem errada bloqueia só a promoção).
    """
    user, session_id, bateria, corpo = _responder_ate_a_sondagem(
        client,
        db_file,
        None,
        avanca_relogio,
        email="ana@example.com",
        resposta_da_sondagem="resposta-errada-xyz",
    )
    user_id = user["id"]
    assert corpo["evidence_state"] == "verificada", corpo
    assert corpo["score"] == 0.0, corpo

    _encerrar(client, session_id)

    insights = _insights(client)
    # A faixa NÃO sobe.
    assert insights["nivel"] == "A1", (
        f"a faixa subiu apesar da sondagem errada: {insights['nivel']}"
    )
    # O `reason` NOMEIA a condição ausente.
    assert insights["reason"], "o `reason` está vazio"
    assert "sondagem não acertada" in insights["reason"], insights["reason"]
    # Nenhuma entrada no histórico (a faixa não mudou).
    perfil = _historico(db_file, user_id)
    assert not perfil["history"], f"histórico não deveria ter entrada: {perfil}"

    # A sessão CONTINUA ELEGÍVEL (o erro da sondagem bloqueia só a
    # promoção, não a elegibilidade nem a consecutividade).
    elegiveis = scoring.eligible_sessions(
        _sessoes(db_file, user_id), _tentativas(db_file, user_id)
    )
    assert any(int(s["id"]) == int(session_id) for s in elegiveis), (
        "a sessão deixou de ser elegível"
    )
    # E a bateria da sessão NÃO foi contaminada pela sondagem (regra 15).
    bateria_final = _bateria_da_sessao(_tentativas(db_file, user_id), session_id)
    assert bateria_final["itens"] == bateria["itens"], bateria_final
    assert bateria_final["accuracy"] == bateria["accuracy"], bateria_final
    assert all(str(i).startswith("A1-") for i in bateria_final["item_ids"])


def test_cadeia_contra_teste_sondagem_nao_verificada_nao_promove(
    client, db_file, avanca_relogio, monkeypatch
):
    """(8c1) CONTRA-TESTE: a sondagem com STT de BAIXA CONFIANÇA.

    A MESMA janela de autorização, com a sondagem respondida com a
    RESPOSTA CERTA mas com uma prova STT de `confidence = 0.5` — prova
    ÍNTEGRA e texto **INALTERADO** (o `text_hash` da prova é igual ao
    do texto submetido) → a evidência é `desconhecida` (com
    `score = 1.0`) → a faixa NÃO sobe e o `reason` nomeia "sondagem
    não verificada".

    O CAMINHO EXERCITADO é o **P6** (baixa confiança), e o teste
    TRAVA isso explicitamente: o `details_json` tem de trazer
    `confidence_low: True` e `origin: "fala"` (prova íntegra, texto
    inalterado) e **NÃO** pode trazer `edited: True` (que seria o
    caminho P4, de texto editado — o que tem PRECEDÊNCIA sobre a
    baixa confiança na tabela normativa da regra 16).

    Sem essas asserções, remover a regra `if confidence_low: return
    "desconhecida"` do motor NÃO faria este arquivo falhar — o
    contra-teste não provaria o caminho que o briefing pede.
    """
    import app.stt as stt

    # O engine de STT FAKE (nenhum modelo, nenhuma GPU): devolve a
    # transcrição com `confidence` baixa (o `avg_logprob` dá 0.5).
    engine = _FakeEngineBaixaConfianca()
    monkeypatch.setattr(stt, "_engine", engine)
    monkeypatch.setenv("STT_PROVIDER", "local")

    # O cenário precisa de uma sessão COM `session_id` para a prova ser
    # emitida (a prova é amarrada à sessão) — a 3ª sessão do cenário.
    user, sessoes, baterias, retencao = _cenario_da_cadeia(
        client, db_file, avanca_relogio, email="ana@example.com"
    )
    user_id = user["id"]

    avanca_relogio(T0 + DIA + timedelta(hours=26))
    sessao = _abrir_plano(client)
    session_id = int(sessao["session_id"])
    itens = _itens_planos(sessao)
    sondagens = [i for i in itens if str(i.get("kind")) == "sondagem"]
    assert len(sondagens) == 1, f"sem sondagem na 3ª sessão: {sessao}"
    sondagem = sondagens[0]

    respondidos = []
    for posicao, item in enumerate(itens):
        if str(item.get("kind")) == "sondagem":
            continue
        if str(item.get("item_kind")) != "verificada":
            continue
        resp = _submeter(
            client,
            session_id,
            item,
            _chave_da_ocorrencia(item),
            submission_id=f"cc1-{posicao}-{item['item_id']}",
        )
        assert resp.status_code == 200, resp.text
        respondidos.append(item)
        if len(respondidos) >= scoring.BAND_MIN_VERIFIED_ITEMS:
            break

    _ate_ate_a_sondagem(
        client, session_id, itens, sondagem, "cc1", respondidos=respondidos
    )

    # A PROVA DE STT: o aluno FALA a resposta certa e o STT a
    # reconhece com BAIXA CONFIANÇA (0.5). O engine FAKE transcreve
    # **a própria resposta** — assim a prova é emitida pelo
    # `/api/stt` (HTTP), amarrada à sessão, com o texto **INALTERADO**
    # (o `text_hash` da prova bate com o texto submetido).
    chave = _chave_da_ocorrencia(sondagem)
    engine.transcreve(chave)
    audio = _wav_de_teste()
    resp = client.post(
        "/api/stt",
        params={
            "lang": "en",
            "client_turn_id": "cc1-sondagem",
            "session_id": int(session_id),
        },
        files={"file": ("clip.wav", audio, "audio/wav")},
    )
    assert resp.status_code == 200, resp.text
    stt_body = resp.json()
    assert stt_body["stt_proof_id"], "o /api/stt não emitiu comprovante"
    assert stt_body["confidence"] < 0.75, stt_body["confidence"]
    # A transcrição é a PRÓPRIA resposta do aluno (o texto inalterado).
    assert stt_body["transcript"] == chave, stt_body["transcript"]
    # O `text_hash` da prova é o do texto NORMALIZADO (o mesmo do
    # servidor) — ele confere com o do texto submetido.
    assert stt_body["text_hash"] == scoring.text_hash(chave)

    # A submissão com a prova: a RESPOSTA CERTA, o texto INALTERADO.
    resp = _submeter(
        client,
        session_id,
        sondagem,
        chave,
        submission_id="cc1-sondagem",
        action="transcricao",
        stt_proof_id=stt_body["stt_proof_id"],
    )
    assert resp.status_code == 200, resp.text
    corpo = resp.json()
    # A evidência é `desconhecida` (baixa confiança) — com o score
    # máximo (o item é FECHADO: o score é determinístico e não depende
    # do STT) — mas a `desconhecida` NÃO move a faixa.
    assert corpo["evidence_state"] == "desconhecida", corpo
    assert corpo["score"] == 1.0, corpo

    # O CAMINHO EXERCITADO É O P6 (BAIXA CONFIANÇA), não o P4 (texto
    # editado): a prova é íntegra e o texto está inalterado.
    detalhes = _detalhes_da_tentativa(db_file, user_id, "cc1-sondagem")
    assert detalhes.get("confidence_low") is True, (
        f"o contra-teste não exercitou a baixa confiança: {detalhes}"
    )
    assert detalhes.get("edited") is not True, (
        f"o contra-teste exercitou o caminho do TEXTO EDITADO: {detalhes}"
    )
    assert detalhes.get("origin") == "fala", (
        f"a prova íntegra não foi reconhecida como fala: {detalhes}"
    )

    # O CONTRATO NORMATIVO do marcador de baixa confiança, isolado.
    #
    # O rebaixamento por baixa confiança tem DOIS guardas redundantes no
    # motor: o MARCADOR (`confidence_low`, derivado do comprovante) e o
    # VALOR (`confidence < STT_MIN_CONFIDENCE`, lido da prova). Com a
    # prova real os dois disparam juntos — por isso, remover SÓ o
    # marcador é um no-op de comportamento e o contra-teste não o
    # notaria. Esta asserção fixa o marcador ISOLADO (o valor
    # ausente): com o valor ausente, SÓ o marcador pode rebaixar — e
    # é ela que torna a remoção do marcador observável.
    assert (
        scoring.classify_evidence(
            "closed_item",
            item_kind="verificada",
            action="transcricao",
            confidence=None,
            confidence_low=True,
            has_proof=True,
        )
        == "desconhecida"
    ), "o marcador de baixa confiança deixou de rebaixar a evidência"
    # E o valor isolado também rebaixa (o outro guarda da regra 16).
    assert (
        scoring.classify_evidence(
            "closed_item",
            item_kind="verificada",
            action="transcricao",
            confidence=0.5,
            confidence_low=False,
            has_proof=True,
        )
        == "desconhecida"
    ), "o valor de confiança baixo deixou de rebaixar a evidência"

    _encerrar(client, session_id)

    insights = _insights(client)
    assert insights["nivel"] == "A1", (
        f"a faixa subiu apesar da sondagem não verificada: {insights['nivel']}"
    )
    assert insights["reason"], "o `reason` está vazio"
    assert "sondagem não verificada" in insights["reason"], insights["reason"]
    perfil = _historico(db_file, user_id)
    assert not perfil["history"], f"histórico não deveria ter entrada: {perfil}"


# ---------------------------------------------------------------------------
# O engine de STT FAKE (o contra-teste 8c1 precisa de uma prova REAL,
# emitida pelo `/api/stt`, com `confidence` BAIXA)
# ---------------------------------------------------------------------------


class _FakeSegment:
    def __init__(self, text, avg_logprob=0.0, start=0.0, end=1.0):
        self.text = text
        self.avg_logprob = avg_logprob
        self.start = start
        self.end = end


class _FakeInfo:
    def __init__(self, language="en"):
        self.language = language


class _FakeModel:
    def __init__(self, segments, language="en"):
        self._segments = segments
        self._language = language

    def transcribe(self, wav_path, language=None, beam_size=5):
        return iter(list(self._segments)), _FakeInfo(self._language)


class _FakeEngineBaixaConfianca:
    """O engine local FAKE: `confidence = 0.5` (abaixo de 0.75).

    `confidence_from_avg_logprob(avg_logprob)` = `clamp(exp(avg_logprob))`
    → `avg_logprob = ln(0.5)` dá exatamente 0.5.

    O texto transcrito é o que o ALUNO FALA — e o teste o faz
    transcrever **a própria resposta** (a chave do item), para que o
    `text_hash` da prova seja **igual** ao do texto submetido: a prova
    fica ÍNTEGRA e o texto **INALTERADO** (é o caminho **P6** — baixa
    confiança — e NÃO o caminho P4, de texto editado).

    Se o engine transcrevesse OUTRO texto, o `text_hash` divergiria e o
    servidor marcaria `edited: true` — o que provaria o caminho
    errado (o `edited` tem precedência sobre a baixa confiança na
    tabela normativa da regra 16).
    """

    def __init__(self, transcript="amigo"):
        self.transcript = transcript
        self.calls = []
        self.model = _FakeModel(
            [_FakeSegment(transcript, math.log(0.5))], "en"
        )

    def transcribe(self, wav_path, language=None):
        self.calls.append({"path": wav_path, "language": language})
        return stt_module.LocalWhisperEngine._transcribe_once(
            self, self.model, wav_path, language
        )

    def transcreve(self, texto: str):
        """Troca a transcrição (o motor FAKE fala o que o teste quiser)."""
        self.transcript = texto
        self.model = _FakeModel(
            [_FakeSegment(texto, math.log(0.5))], "en"
        )
        return self


def _wav_de_teste():
    """Um WAV 1s mono 16 kHz (o mesmo formato do `tests/test_stt_api.py`)."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(b"\x00\x00" * 16000)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# (8e) O AJUSTE DO PLATEAU MANIFESTA-SE NOS DOIS DESTINOS E EM NENHUM OUTRO
# ---------------------------------------------------------------------------


def _plano_do_aluno(client, *, support_level, email="ana@example.com", user_id=None):
    """O plano de hoje de um aluno com um `support_level` gravado.

    O `support_level` é o que o MOTOR grava no plateau (o todo 5 é o
    dono) — o teste só o PREPARA, pelo MESMO caminho de escrita do
    motor (`user_learning.support_level`), sem tocar em `app/`.
    """
    user = _aluno(client, email=email)
    conn = db.get_connection()
    try:
        with conn:
            conn.execute(
                "UPDATE user_learning SET support_level = ? WHERE user_id = ?",
                (support_level, int(user["id"])),
            )
    finally:
        conn.close()
    plano = _plano(client)
    subs = {}
    for item in plano["itens"]:
        for sub in (item.get("sub_itens") or []):
            rotulo = str(sub.get("step_id") or "").rsplit("-", 1)[-1]
            subs.setdefault(rotulo, sub)
    return user, plano, subs


def _praticar_producao(client, unit_id, passo, *, prefixo):
    """Pratica o `s3`/`s4` de uma unidade num dia (pela API).

    A produção livre (`s4`) é o que põe a unidade na fila de repetição
    e faz o `s4` ser reacessível como SUB-ITEM da tarefa `new` (o
    outro caminho pelo qual o `s4` entra no plano).
    """
    sessao = _abrir_plano(client, unit_id=unit_id)
    sid = int(sessao["session_id"])
    itens = _itens_planos(sessao)
    alvo = _item_por_step(itens, passo)
    if alvo is None:
        _encerrar(client, sid)
        return False
    indice = itens.index(alvo)
    for posicao, item in enumerate(itens[:indice]):
        resp = _submeter(
            client,
            sid,
            item,
            _resposta_do_item(item),
            submission_id=f"{prefixo}-{posicao}-{item['item_id']}",
        )
        assert resp.status_code == 200, resp.text
    resp = _submeter(client, sid, alvo, PRODUCAO, submission_id=f"{prefixo}-alvo")
    assert resp.status_code == 200, resp.text
    assert resp.json()["evidence_state"] == "praticada"
    _encerrar(client, sid)
    return True


def _plano_com_s4_na_tarefa_new(client, *, support_level, email):
    """O plano de um aluno em que o `s4` aparece como SUB-ITEM da tarefa
    `new` (e não só como `repeat`).

    Esse é o OUTRO caminho pelo qual o `s4` entra no plano: quando a
    unidade alvo já tem TODOS os seus itens fechados avaliados, a
    tarefa `new` oferece a produção livre como sub-item. Sem este
    cenário, a verificação do 8e cobria só o `s4` que chega como
    `repeat` — e a vazão do ajuste para o `s4` DENTRO da tarefa `new`
    passava despercebida.

    O CENÁRIO (pelo mesmo caminho de produção do motor):
      1. os itens FECHADOS de TODA a faixa são avaliados (pela API) —
         sem isso, a tarefa `new` completa a bateria com itens de
         OUTRA unidade e o `s4` nunca entra como sub-item;
      2. o `s3` e o `s4` da unidade alvo são praticados;
      3. no dia seguinte, a tarefa `new` da unidade alvo oferece o `s4`
         como sub-item.
    """
    user = _aluno(client, email=email)
    conn = db.get_connection()
    try:
        with conn:
            conn.execute(
                "UPDATE user_learning SET support_level = ? WHERE user_id = ?",
                (support_level, int(user["id"])),
            )
    finally:
        conn.close()

    # (1) TODOS os itens FECHADOS da FAIXA avaliados — pela API.
    #     (a tarefa `new` completa a bateria com itens de OUTRA unidade
    #     da mesma faixa enquanto houver item fechado por avaliar).
    #
    #     Cada unidade é avaliada num DIA PROPRIO (o `plan/start` é
    #     idempotente no mesmo dia: um segundo `plan/start` no mesmo
    #     dia com outro `plan_id` é `409 plano_desatualizado`).
    import app.learning as learn

    unidades_a1 = [
        str(u["id"]) for u in curriculum.all_units() if str(u.get("nivel")) == "A1"
    ]
    for indice, unit_id in enumerate(unidades_a1):
        learn._relogio_do_servidor = lambda m=T0 + indice * DIA: m
        try:
            # O `plan/start` faz o ROLLOVER (encerra a sessao do dia
            # anterior) ANTES de validar o `plan_id` — e o
            # encerramento muda a fila de repeticao, logo muda o
            # plano. Por isso o `plan_id` e lido DEPOIS do rollover:
            # o `plan/start` e repetido ate casar (a 2a tentativa ja
            # ve o plano estavel).
            sessao = None
            for _tentativa in range(3):
                try:
                    sessao = _abrir_plano(client, unit_id=unit_id)
                    break
                except AssertionError:
                    continue
            assert sessao is not None, (
                f"o plan/start nao casou para a unidade {unit_id}"
            )
            session_id = int(sessao["session_id"])
            itens = _itens_planos(sessao)
            for posicao, item in enumerate(itens):
                if str(item.get("item_kind")) != "verificada":
                    continue
                # O item SRS não é um item de CURRÍCULO (o `item_id` é
                # o `vocab_id`): ele não tem chave curada de item
                # fechado — ele responde pelo canal de revisão.
                if curriculum.get_item(str(item["item_id"])) is None:
                    continue
                resp = _submeter(
                    client,
                    session_id,
                    item,
                    _chave_da_ocorrencia(item),
                    submission_id=f"s4new-{unit_id}-{posicao}-{item['item_id']}",
                )
                assert resp.status_code == 200, resp.text
            _encerrar(client, session_id)
        finally:
            learn._relogio_do_servidor = lambda: T0

    # (2) O `s3` e o `s4` da unidade alvo praticados (as DUAS producoes).
    #     O `s3` vem como sub-item da tarefa `new` (a unidade alvo ja
    #     nao tem item fechado por avaliar) e o `s4` vem como `repeat`
    #     (a primeira producao livre da unidade).
    dia_s3 = T0 + len(unidades_a1) * DIA
    dia_s4 = dia_s3 + DIA
    learn._relogio_do_servidor = lambda: dia_s3
    try:
        assert _praticar_producao(client, "A1-U1", "s3", prefixo="s4new-s3")
        learn._relogio_do_servidor = lambda: dia_s4
        assert _praticar_producao(client, "A1-U1", "s4", prefixo="s4new-s4")
    finally:
        learn._relogio_do_servidor = lambda: T0

    # (3) O dia seguinte, ANTES de completar o intervalo de 24h: a
    #     repeticao espacada do `s4` AINDA nao e elegivel — logo o
    #     `repeat` e NULO e a tarefa `new` da unidade alvo oferece o
    #     `s4` como SUB-ITEM (o OUTRO caminho pelo qual o `s4` entra
    #     no plano).
    learn._relogio_do_servidor = lambda: dia_s4 + timedelta(hours=16)
    try:
        plano = _plano(client, unit_id="A1-U1")
    finally:
        learn._relogio_do_servidor = lambda: T0
    return user, plano


def test_ajuste_do_plateau_manifesta_nos_dois_destinos_e_em_nenhum_outro(
    client, db_file
):
    """(8e) O AJUSTE DO PLATEAU: `s3` com APOIO, `s2` com EXIGÊNCIA
    REDUZIDA, `s4` sem NENHUMA das duas — e a bateria NÃO muda.

    O que se prova, por HTTP:

    - com `support_level='scaffold_alto'` (o que o motor grava no
      plateau — todo 5), o item `s3` do plano seguinte **traz o APOIO**
      (a frase-modelo da UNIDADE, que ensina) e o item `s2` tem a
      **EXIGÊNCIA REDUZIDA** (resposta mais curta: uma palavra em vez
      de uma frase);
    - com `sem_scaffold`, o `s3` **não** traz apoio;
    - o `s4` **não** recebe nenhuma das duas;
    - **nenhuma** das duas altera a contagem da bateria
      (`BAND_MIN_VERIFIED_ITEMS` continua 3).

    O APOIO do `s3` NUNCA carrega a chave do item avaliado: a
    frase-modelo vem da UNIDADE (com o branco `____`), e a resposta do
    `s3` NÃO é a chave de nenhum item `verificada` — o apoio ENSINA,
    não entrega a resposta.
    """
    # --- O CENÁRIO COM `scaffold_alto` (o plateau do motor) --------------
    _, plano_alto, subs_alto = _plano_do_aluno(
        client, support_level="scaffold_alto"
    )
    assert plano_alto["apoio"]["support_level"] == "scaffold_alto"
    assert "s3" in plano_alto["apoio"]["passos"]
    assert plano_alto["apoio"]["exigencia_reduzida"] is True

    s3_alto = subs_alto["s3"]
    s2_alto = subs_alto["s2"]

    # (i) O `s3` TRAZ O APOIO.
    assert s3_alto.get("apoio") is True, (
        f"com scaffold_alto o s3 não traz apoio: {s3_alto.get('apoio')}"
    )
    apoio = s3_alto.get("support") or {}
    frase = str(apoio.get("phrase") or "")
    assert frase, "o s3 com apoio não traz a frase-modelo da unidade"
    # A frase-modelo é da UNIDADE (ela tem o branco da produção).
    assert "____" in frase, f"a frase-modelo não tem o branco: {frase!r}"
    # O BANCO DE APOIO é da UNIDADE (palavras curadas dela).
    banco = [str(p) for p in (apoio.get("word_bank") or [])]
    assert banco, "o s3 com apoio não traz o banco de palavras da unidade"
    vocab = {str(w["en"]) for w in curriculum.unit_vocab("A1-U1")}
    assert all(p in vocab for p in banco), f"banco fora da unidade: {banco}"

    # O APOIO NUNCA carrega a chave do item AVALIADO: a chave curada
    # (o `answer_key` do servidor) de nenhum item `verificada` do plano
    # pode aparecer no apoio do `s3`. A verificação lê o gabarito no
    # CURRÍCULO (o servidor) — o gabarito nunca sai da API pública.
    gabaritos = set()
    for item in plano_alto["itens"]:
        for sub in (item.get("sub_itens") or []):
            if str(sub.get("item_kind")) != "verificada":
                continue
            bruto = curriculum.get_item(str(sub["item_id"])) or {}
            if bruto.get("answer_key"):
                gabaritos.add(str(bruto["answer_key"]))
    assert gabaritos, "o plano não brought nenhum item verificável"
    apoio_serializado = json.dumps(apoio, ensure_ascii=False).lower()
    for gabarito in gabaritos:
        assert gabarito.lower() not in apoio_serializado, (
            f"o apoio do s3 carrega a chave do item avaliado: {gabarito!r}"
        )

    # (ii) O `s2` TEM A EXIGÊNCIA REDUZIDA (uma PALAVRA, não uma frase).
    assert s2_alto.get("variante") == "curta", (
        f"com scaffold_alto o s2 não é a variante curta: {s2_alto.get('variante')}"
    )
    assert s2_alto.get("item_type") == "translation", s2_alto.get("item_type")
    enunciado = str(s2_alto.get("prompt_pt") or "")
    assert "UMA palavra" in enunciado, (
        f"o s2 curto não pede uma palavra: {enunciado!r}"
    )
    # A RESPOSTA ESPERADA é mais curta: uma palavra do vocabulário da
    # unidade (e NÃO a frase de palavras-chave do `s2` normal).
    assert "using the keywords" not in enunciado and "palavras-chave" not in enunciado

    # (iii) A BATERIA NÃO MUDA (o ajuste NÃO soma nem tira itens).
    assert plano_alto["bateria"]["alvo"] == scoring.BAND_MIN_VERIFIED_ITEMS
    assert plano_alto["bateria"]["itens"] >= scoring.BAND_MIN_VERIFIED_ITEMS
    assert plano_alto["bateria"]["completa"] is True
    # Os itens da bateria são os MESMOS `item_id` (o `s2` continua
    # sendo o MESMO item — só a VARIANTE da resposta muda).
    ids_alto = sorted(
        {
            str(sub["item_id"])
            for item in plano_alto["itens"]
            for sub in (item.get("sub_itens") or [])
            if str(sub.get("item_kind")) == "verificada"
        }
    )
    assert len(ids_alto) >= scoring.BAND_MIN_VERIFIED_ITEMS

    # --- O CENÁRIO COM `sem_scaffold` -----------------------------------
    _, plano_sem, subs_sem = _plano_do_aluno(
        client, support_level="sem_scaffold", email="bob@example.com"
    )
    assert plano_sem["apoio"]["support_level"] == "sem_scaffold"
    assert plano_sem["apoio"]["passos"] == []
    assert plano_sem["apoio"]["exigencia_reduzida"] is False

    # (iv) Com `sem_scaffold`, o `s3` NÃO traz apoio.
    assert subs_sem["s3"].get("apoio") is False, (
        f"com sem_scaffold o s3 ainda traz apoio: {subs_sem['s3'].get('apoio')}"
    )
    # E o `s2` volta à exigência NORMAL (frase de palavras-chave).
    assert subs_sem["s2"].get("variante") == "normal", (
        f"com sem_scaffold o s2 não voltou ao normal: {subs_sem['s2'].get('variante')}"
    )

    # (v) A BATERIA TAMBÉM NÃO MUDA no cenário sem apoio (3 continua 3).
    assert plano_sem["bateria"]["alvo"] == scoring.BAND_MIN_VERIFIED_ITEMS
    ids_sem = sorted(
        {
            str(sub["item_id"])
            for item in plano_sem["itens"]
            for sub in (item.get("sub_itens") or [])
            if str(sub.get("item_kind")) == "verificada"
        }
    )
    assert ids_sem == ids_alto, (
        f"o ajuste do plateau mudou a contagem da bateria: "
        f"{ids_sem} != {ids_alto}"
    )

    # (vi) O AJUSTE NÃO VAZA PARA NENHUM OUTRO ITEM DO PLANO — nem
    # para o `s4` (a produção livre que conta para o domínio, regra 2),
    # nem para o `repeat`, nem para qualquer outro item.
    #
    # A verificação varre o PLANO INTEIRO (itens de topo E sub-itens):
    # o apoio só pode ir para o `s3` e a exigência reduzida só para o
    # `s2`. Um item de qualquer outro passo que os receba é uma VAZÃO
    # — e esta é a rede que pega a mutação do motor que faz o ajuste
    # vazar.
    vazamentos_alto = _vazou_ajuste(plano_alto)
    assert not vazamentos_alto, (
        f"o ajuste do plateau vazou para fora do s3/s2: {vazamentos_alto}"
    )
    vazamentos_sem = _vazou_ajuste(plano_sem)
    assert not vazamentos_sem, (
        f"o ajuste do plateau vazou no cenário sem apoio: {vazamentos_sem}"
    )

    # O `s4` só aparece no plano quando há fila de repetição; para
    # observá-lo, o aluno precisa de um `s3` já praticado.
    _sem_s4, plano_s4, subs_s4 = _plano_com_s4(
        client, support_level="scaffold_alto", email="carla@example.com"
    )
    s4 = subs_s4.get("s4")
    assert s4 is not None, "o cenário do s4 não trouxe o item de produção livre"
    # O `s4` NÃO recebe nenhuma das duas.
    assert s4.get("apoio") in (None, False), (
        f"o s4 recebeu o apoio do plateau: {s4.get('apoio')}"
    )
    assert s4.get("variante") == "normal", (
        f"o s4 recebeu a exigência reduzida: {s4.get('variante')}"
    )
    # E a varredura do plano INTEIRO (com o `s4` presente) também não
    # acha vazamento — é o que pega o ajuste vazando para o `repeat`.
    vazamentos_s4 = _vazou_ajuste(plano_s4)
    assert not vazamentos_s4, (
        f"o ajuste do plateau vazou no plano com o s4: {vazamentos_s4}"
    )
    # E o `s4` NUNCA entra na bateria (a produção livre não é `verificada`).
    ids_s4 = [
        str(sub["item_id"])
        for item in plano_s4["itens"]
        for sub in (item.get("sub_itens") or [])
        if str(sub.get("item_kind")) == "verificada"
    ]
    assert not any(str(i).endswith("-s4-i1") for i in ids_s4), ids_s4

    # (vii) O `s4` COMO SUB-ITEM DA TAREFA `new` (o OUTRO caminho pelo
    # qual o `s4` entra no plano) — a varredura do plano inteiro tem de
    # cobri-lo também. Sem este cenário, a vazão do ajuste para o `s4`
    # dentro da tarefa `new` passava despercebida.
    _sem_s4b, plano_s4b = _plano_com_s4_na_tarefa_new(
        client, support_level="scaffold_alto", email="dora@example.com"
    )
    subs_s4b = [
        sub
        for item in plano_s4b["itens"]
        for sub in (item.get("sub_itens") or [])
        if str(sub.get("step_id") or "").endswith("-s4")
    ]
    assert subs_s4b, (
        "o cenário não produziu o s4 como sub-item da tarefa `new`: "
        f"{plano_s4b['itens']}"
    )
    for sub in subs_s4b:
        assert sub.get("apoio") in (None, False), (
            f"o s4 da tarefa `new` recebeu o apoio do plateau: {sub.get('apoio')}"
        )
        assert sub.get("variante") == "normal", (
            f"o s4 da tarefa `new` recebeu a exigência reduzida: {sub.get('variante')}"
        )
    # E a varredura do plano INTEIRO (com o `s4` nos dois caminhos).
    vazamentos_s4b = _vazou_ajuste(plano_s4b)
    assert not vazamentos_s4b, (
        f"o ajuste do plateau vazou no plano com o s4 da tarefa `new`: "
        f"{vazamentos_s4b}"
    )


def _todos_os_itens(plano, *, incluir_sub=True):
    """TODOS os itens do plano (de topo E os sub-itens), achatados.

    O ajuste do plateau tem de ser verificado em TODOS eles — não
    apenas no `s4`: a vazão do apoio (para o `repeat`, para o `s4`
    dentro da tarefa `new`, para qualquer outro item) só é detectável
    se a verificação varre o plano INTEIRO.
    """
    saida = []
    for item in plano.get("itens") or []:
        saida.append(item)
        if not incluir_sub:
            continue
        for sub in item.get("sub_itens") or []:
            saida.append(sub)
    return saida


def _vazou_ajuste(plano, *, rotulo_passo=None):
    """Os itens do plano que receberam o AJUSTE do plateau indevidamente.

    A VAZÃO é o apoio (`apoio=True`) ou a exigência reduzida
    (`variante='curta'`) num item que NÃO é o destino da ação:
      - o apoio só pode ir para o `s3`;
      - a exigência reduzida só pode ir para o `s2`.
    """
    vazamentos = []
    for item in _todos_os_itens(plano):
        rotulo = str(item.get("step_id") or "").rsplit("-", 1)[-1]
        if rotulo_passo is not None and rotulo != rotulo_passo:
            continue
        achados = []
        if item.get("apoio") is True and rotulo != "s3":
            achados.append("apoio")
        if str(item.get("variante") or "") == "curta" and rotulo != "s2":
            achados.append("exigencia_reduzida")
        if achados:
            vazamentos.append(
                {
                    "item_id": item.get("item_id"),
                    "step_id": item.get("step_id"),
                    "kind": item.get("kind"),
                    "vazou": achados,
                }
            )
    return vazamentos


def _plano_com_s4(client, *, support_level, email):
    """O plano de um aluno que JÁ PRATICOU o `s3` (a fila oferece o `s4`).

    A prática do `s3` é gravada pelo MESMO caminho de produção do
    motor (`attempts/evidence_state='praticada'`) — o teste monta a
    evidência do `s3` pela API, num dia anterior, e só então lê o
    plano do dia seguinte (onde o `s4` entra como `repeat`).
    """
    user = _aluno(client, email=email)
    conn = db.get_connection()
    try:
        with conn:
            conn.execute(
                "UPDATE user_learning SET support_level = ? WHERE user_id = ?",
                (support_level, int(user["id"])),
            )
    finally:
        conn.close()

    # O dia 0: o `s3` é praticado (a entrega da produção guiada).
    sessao = _abrir_plano(client)
    session_id = int(sessao["session_id"])
    itens = _itens_planos(sessao)
    s3 = _item_por_step(itens, "s3")
    assert s3 is not None, "o plano não trouxe o s3"
    # O cursor: os itens ANTERIORES ao `s3` são respondidos antes.
    indice = itens.index(s3)
    for posicao, item in enumerate(itens[:indice]):
        resp = _submeter(
            client,
            session_id,
            item,
            _resposta_do_item(item),
            submission_id=f"s4-prep-{posicao}-{item['item_id']}",
        )
        assert resp.status_code == 200, resp.text
    resp = _submeter(
        client,
        session_id,
        s3,
        PRODUCAO,
        submission_id="s4-prep-s3",
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["evidence_state"] == "praticada"
    _encerrar(client, session_id)

    # O dia seguinte: o `s4` entra na fila de repetição.
    import app.learning as learn

    learn._relogio_do_servidor = lambda: T0 + DIA
    try:
        plano = _plano(client)
    finally:
        learn._relogio_do_servidor = lambda: T0
    subs = {}
    for item in plano["itens"]:
        for sub in (item.get("sub_itens") or []):
            rotulo = str(sub.get("step_id") or "").rsplit("-", 1)[-1]
            subs.setdefault(rotulo, sub)
        if str(item.get("step_id") or "").endswith("-s4"):
            subs["s4"] = item
    return user, plano, subs
