"""Todo 10 — prompt com goal, meta e familia-alvo + parse tolerante.

Cobre os 10 criterios de aceitacao do briefing do todo 10:

(0) REGRA NORMATIVA DO PARSE: para CADA um dos 4 casos de `correction`
    invalida (sem `explanation_pt` / `corrected` vazio / `correction`
    nao-objeto / `correction` ausente) o `reply` do aluno e PRESERVADO
    e o mock LLM e chamado 1 vez (sem retry). O `reply` ausente e o
    UNICO caso que derruba o payload;
(1) o prompt de uma sessao com `goal='viagem'` e `meta_dia_min=15`
    contem o objetivo e a meta;
(1b) `goal` NULL (onboarding pulado) nao quebra o prompt: o objetivo
    entra como "sem afinidade" (a entrada padrao do
    `GOAL_TASK_AFFINITY`) e o prompt e montado normalmente;
(2) o prompt de A1-U1 contem >=8 pares en/pt do `vocabulario` de A1-U1
    e >=2 `frases_modelo`;
(3) o prompt NAO contem mais de 8 itens de vocabulario (limite de
    contexto);
(4) com `family='preposicao'` ativa, o prompt contem a instrucao de
    focar a familia e o schema aceita `correction.family` /
    `correction.rung_achieved`;
(5) payload sem `explanation_pt` -> parse OK, `explanation_pt` preenchido
    pelo fallback e o turno NAO e perdido (1 chamada, sem retry);
(6) payload com `correction` = string -> parse rejeita SO a correcao e
    preserva o `reply`;
(7) payload totalmente malformado -> fallback AMIGAVEL (nao JSON cru);
(8) `new_vocab` com 7 itens -> so 3 sao persistidos (teto em Python);
(9) `level_suggestion='C1'` -> `level_suggestion_applied == False` e
    `user_learning.nivel` inalterado.

LLM mock = tests/mock_llm_server.py (HTTP real local em thread, porta
efemera, zero GPU). DB temporario via DB_PATH.
"""

import importlib.util
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
from fastapi.testclient import TestClient

from app import auth, curriculum, db, errors, plan, tutor
from app.main import app

_mock_path = Path(__file__).resolve().parent / "mock_llm_server.py"
_spec = importlib.util.spec_from_file_location("mock_llm_server", _mock_path)
mock_llm_server = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mock_llm_server)

CURRICULUM = json.loads(
    (Path(__file__).resolve().parent.parent / "app" / "curriculum.json").read_text(
        encoding="utf-8"
    )
)
UNIT_A1U1 = CURRICULUM["units"]["A1"][0]


@pytest.fixture()
def db_file(tmp_path, monkeypatch):
    path = tmp_path / "test.db"
    monkeypatch.setenv("DB_PATH", str(path))
    monkeypatch.setenv("ALLOW_REGISTRATION", "1")
    monkeypatch.setenv("LLM_WARMUP", "0")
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


def _log_text(server):
    if server.log_path and Path(server.log_path).exists():
        return Path(server.log_path).read_text(encoding="utf-8")
    return json.dumps(server.last_request or {})


def _prompt(server):
    """O system prompt capturado pelo mock (o que o modelo REALmente vê)."""
    data = json.loads(_log_text(server))
    msgs = data.get("messages") or []
    return "\n".join(
        str(m.get("content", "")) for m in msgs if m.get("role") == "system"
    )


def _onboarding(client, **kwargs):
    resp = client.post("/api/learning/onboarding", json=kwargs)
    assert resp.status_code == 200, resp.text
    return resp.json()


# ---------------------------------------------------------------- (1) goal


def test_prompt_goal_viagem_contem_objetivo_e_meta(client, mock_llm):
    """(1) `goal='viagem'` + `meta_dia_min=15`: o prompt traz o OBJETIVO
    e a META diaria (o dado capturado no onboarding que nunca era lido)."""
    _register(client)
    _onboarding(client, goal="viagem")
    resp = client.post("/api/chat", json={"message_en": "Hello there"})
    assert resp.status_code == 200, resp.text
    prompt = _prompt(mock_llm)
    # O objetivo entra pelo nome da chave do mapa curado...
    assert "LEARNER GOAL (viagem)" in prompt
    # ...e pela ENFASE de viagem (frases practicas de viagem).
    assert "travel English" in prompt
    assert "transport" in prompt
    # A meta diaria entra como orcamento de tempo.
    assert "DAILY TIME BUDGET" in prompt
    assert "15 minutes" in prompt


def test_prompt_goal_trabalho_muda_a_enfase(client, mock_llm):
    """O objetivo escolhe o TOM/ÊNFASE: `trabalho` nao produz a enfase
    de viagem (e vice-versa) — o prompt molda a tarefa pelo objetivo."""
    _register(client)
    _onboarding(client, goal="trabalho")
    resp = client.post("/api/chat", json={"message_en": "Hello there"})
    assert resp.status_code == 200, resp.text
    prompt = _prompt(mock_llm)
    assert "LEARNER GOAL (trabalho)" in prompt
    assert "professional English for work" in prompt
    assert "travel English" not in prompt


def test_prompt_goal_null_cai_em_sem_afinidade(client, mock_llm):
    """(1b) `goal` NULL (onboarding pulado) NAO quebra o prompt: o
    objetivo entra como "sem afinidade" (entrada padrao do
    `GOAL_TASK_AFFINITY`) e o prompt e montado normalmente."""
    _register(client)
    # Sem onboarding: `user_prefs.goal` e NULL.
    prefs = db.get_user_prefs(1)
    assert prefs is None or dict(prefs).get("goal") is None
    resp = client.post("/api/chat", json={"message_en": "Hello there"})
    assert resp.status_code == 200, resp.text
    prompt = _prompt(mock_llm)
    assert f"LEARNER GOAL ({plan.GOAL_SEM_AFINIDADE})" in prompt
    assert "no stated goal yet" in prompt
    # A META cai no default (15) quando o aluno nao tem linha de perfil.
    assert "15 minutes" in prompt


def test_prompt_goal_invalido_cai_em_sem_afinidade(client, mock_llm):
    """`goal` invalido (fora do conjunto) cai no mesmo "sem afinidade"."""
    _register(client)
    # Grava direto no prefs (a API de onboarding rejeita goal invalido).
    with db.get_connection() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO user_prefs (user_id, goal) VALUES (?, ?)",
            (1, "goal_invalido_xyz"),
        )
    resp = client.post("/api/chat", json={"message_en": "Hello there"})
    assert resp.status_code == 200, resp.text
    prompt = _prompt(mock_llm)
    assert f"LEARNER GOAL ({plan.GOAL_SEM_AFINIDADE})" in prompt


def test_prompt_meta_dia_min_custom_entra_no_prompt(client, mock_llm):
    """A meta lida de `user_learning.meta_dia_min` entra no prompt."""
    _register(client)
    db.set_user_learning(1, nivel="A1", meta_dia_min=25)
    resp = client.post("/api/chat", json={"message_en": "Hello there"})
    assert resp.status_code == 200, resp.text
    prompt = _prompt(mock_llm)
    assert "25 minutes" in prompt
    assert "15 minutes" not in prompt


# ------------------------------------------------------- (2)(3) curriculo


def test_prompt_curriculo_traz_vocabulario_e_frases_modelo(client, mock_llm):
    """(2) O conteudo curado da UNIDADE entra no prompt: >=8 pares
    en/pt do `vocabulario` de A1-U1 e >=2 `frases_modelo`."""
    _register(client)
    resp = client.post(
        "/api/chat",
        json={"message_en": "Hello there", "lesson_unit_id": "A1-U1"},
    )
    assert resp.status_code == 200, resp.text
    prompt = _prompt(mock_llm)
    vocab = UNIT_A1U1["vocabulario"]
    # >=8 pares en/pt presentes.
    achados = 0
    for word in vocab:
        if f"{word['en']} = {word['pt']}" in prompt:
            achados += 1
    assert achados >= 8, f"so {achados} pares en/pt no prompt"
    # >=2 frases-modelo presentes.
    frases = [f for f in UNIT_A1U1["frases_modelo"] if f in prompt]
    assert len(frases) >= 2, f"so {len(frases)} frases-modelo no prompt"


def test_prompt_curriculo_respeita_o_teto_de_vocabulario(client, mock_llm):
    """(3) O prompt NAO carrega mais de 8 itens de vocabulario (limite
    de contexto/VRAM)."""
    _register(client)
    resp = client.post(
        "/api/chat",
        json={"message_en": "Hello there", "lesson_unit_id": "A1-U1"},
    )
    assert resp.status_code == 200, resp.text
    prompt = _prompt(mock_llm)
    linha_vocab = [ln for ln in prompt.splitlines() if ln.startswith("Unit vocabulary")]
    assert linha_vocab, "o bloco de vocabulario nao esta no prompt"
    itens = linha_vocab[0].split(":", 1)[1]
    pares = [p for p in itens.split(",") if "=" in p]
    assert len(pares) <= tutor.PROMPT_MAX_VOCAB, f"{len(pares)} itens de vocabulario"
    assert len(pares) == 8, "A1-U1 tem 12 palavras: o teto de 8 vale"


def test_prompt_curriculo_usa_a_fonte_unica(app_curriculum=None):
    """O conteudo do prompt vem de `app.curriculum.content_for_prompt`
    (fonte unica) — nao de uma copia em JS/JSON do prompt."""
    conteudo = curriculum.content_for_prompt("A1-U1")
    assert conteudo["unit_id"] == "A1-U1"
    assert conteudo["vocabulario"]
    assert conteudo["frases_modelo"]
    assert conteudo["topicos_conversa"]


# ------------------------------------------------------- (4) familia-alvo


def test_prompt_familia_ativa_instrui_o_foco_unico(client, mock_llm):
    """(4) Com `family='preposicao'` ativa, o prompt contem a instrucao
    de focar AQUELE familia (uma por vez, nunca uma lista) e o schema
    aceita `correction.family` / `correction.rung_achieved`."""
    _register(client)
    resp = client.post("/api/chat", json={"message_en": "Hello there"})
    assert resp.status_code == 200, resp.text
    sessao_id = resp.json()["session_id"]
    # Ativa a familia na sessao (fonte: `app/errors.py`, uma por sessao).
    errors.activate_family(
        1, sessao_id, {"family": "preposicao"}, "occ-1", "A1-U1-s1-i1"
    )
    resp2 = client.post(
        "/api/chat",
        json={"message_en": "I go to school", "session_id": sessao_id},
    )
    assert resp2.status_code == 200, resp2.text
    prompt = _prompt(mock_llm)
    assert "TARGET ERROR FAMILY (preposicao)" in prompt
    assert "one family per session, never a list" in prompt
    # O schema JSON novo expoe os dois campos.
    assert '"family": string|null' in prompt
    assert '"rung_achieved": integer|null' in prompt


def test_prompt_sem_familia_ainda_limita_a_uma_correcao(client, mock_llm):
    """Sem familia ativa, o prompt ainda limita a UMA correcao por turno."""
    _register(client)
    resp = client.post("/api/chat", json={"message_en": "Hello there"})
    assert resp.status_code == 200, resp.text
    prompt = _prompt(mock_llm)
    assert "Correct at most ONE thing per turn" in prompt
    assert "TARGET ERROR FAMILY" not in prompt


def test_prompt_nunca_da_nota(client, mock_llm):
    """A IA NUNCA da nota: ela ensina, e a avaliacao deterministica e do
    servidor (`app/scoring.py`)."""
    _register(client)
    resp = client.post("/api/chat", json={"message_en": "Hello there"})
    assert resp.status_code == 200, resp.text
    prompt = _prompt(mock_llm)
    assert "never give a score" in prompt
    assert "not a grader" in prompt


# ------------------------------------------------ (0)(5)(6) parse tolerante


def test_parse_malformed_correction_invalida_nunca_derruba_o_turno(client, mock_llm):
    """(0) REGRA NORMATIVA: os 4 casos de `correction` invalida
    preservam o `reply` e NAO custam retry (1 chamada so)."""
    _register(client)
    casos = [
        # sem `explanation_pt`
        {"reply_en": "I went yesterday.", "correction": {"corrected": "I went yesterday."}},
        # `corrected` vazio
        {"reply_en": "I went yesterday.", "correction": {"corrected": "", "explanation_pt": "x"}},
        # `correction` nao-objeto
        {"reply_en": "I went yesterday.", "correction": "I went yesterday."},
        # `correction` ausente
        {"reply_en": "I went yesterday."},
    ]
    for caso in casos:
        # O parse aceita o payload e preserva o reply do aluno.
        parsed = tutor.parse_tutor_payload(json.dumps(caso))
        assert parsed is not None, caso
        assert parsed["reply_en"] == "I went yesterday.", caso
        # E o turno REAL custa 1 chamada so (sem retry): o parse
        # tolerante torna o payload VALIDO, logo nao ha 2a chamada.
        monkey_calls = []
        real = tutor._call_llm_once

        def _fake(messages, _real=real, _calls=monkey_calls):
            _calls.append(messages)
            return json.dumps(caso)

        tutor._call_llm_once = _fake
        try:
            antes = mock_llm.request_count
            resp = client.post("/api/chat", json={"message_en": "I go yesterday"})
        finally:
            tutor._call_llm_once = real
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["reply_en"] == "I went yesterday.", caso
        # 1 chamada: o parse ACEITOU o payload -> nao houve retry.
        assert len(monkey_calls) == 1, caso
        assert mock_llm.request_count == antes


def test_parse_correction_string_preserva_o_reply():
    """(6) `correction` = string (nao dict): o parse rejeita SO a
    correcao e preserva o `reply`."""
    parsed = tutor.parse_tutor_payload(
        json.dumps({"reply_en": "I went yesterday.", "correction": "I went yesterday."})
    )
    assert parsed is not None
    assert parsed["reply_en"] == "I went yesterday."
    assert parsed["correction"] is None
    # `repeat_en` sem correcao e `None` (so existe com correcao).
    assert parsed["repeat_en"] is None


def test_parse_missing_explanation_ganha_fallback():
    """(5) `correction` sem `explanation_pt`: a correcao e MANTIDA e a
    explicacao e preenchida pelo fallback (derivado da familia)."""
    parsed = tutor.parse_tutor_payload(
        json.dumps({"reply_en": "I went yesterday.", "correction": {"corrected": "I went yesterday."}})
    )
    assert parsed is not None
    assert parsed["reply_en"] == "I went yesterday."
    assert parsed["correction"] is not None
    assert parsed["correction"]["corrected"] == "I went yesterday."
    assert parsed["correction"]["explanation_pt"].strip()
    # Com familia ativa, o fallback deriva dela.
    com_familia = tutor.parse_tutor_payload(
        json.dumps({"reply_en": "Hi.", "correction": {"corrected": "He go home."}}),
        family="preposicao",
    )
    assert "preposicao" in com_familia["correction"]["explanation_pt"]


def test_parse_correction_ausente_preserva_o_reply():
    """`correction` ausente: o turno e salvo sem correcao, com o reply
    preservado."""
    parsed = tutor.parse_tutor_payload(json.dumps({"reply_en": "Hi!"}))
    assert parsed is not None
    assert parsed["reply_en"] == "Hi!"
    assert parsed["correction"] is None


def test_parse_malformed_sem_reply_derruba_o_payload():
    """O `reply` ausente e o UNICO caso que derruba o payload."""
    assert tutor.parse_tutor_payload(json.dumps({"correction": {"corrected": "x"}})) is None
    assert tutor.parse_tutor_payload(json.dumps({"reply_en": None, "reply_pt": "  "})) is None
    assert tutor.parse_tutor_payload(json.dumps({"reply_en": "", "reply_pt": ""})) is None
    # Nem JSON: payload invalido.
    assert tutor.parse_tutor_payload("THIS IS NOT JSON AT ALL {{{") is None


def test_parse_aceita_family_e_rung_achieved():
    """O schema novo expoe `correction.family` e `correction.rung_achieved`
    (a SUGESTAO do LLM — o degrau gravado e do servidor)."""
    parsed = tutor.parse_tutor_payload(
        json.dumps(
            {
                "reply_en": "I go home.",
                "correction": {
                    "corrected": "I go home.",
                    "explanation_pt": "Use 'at'.",
                    "family": "preposicao",
                    "rung_achieved": 2,
                },
            }
        )
    )
    assert parsed["correction"]["family"] == "preposicao"
    assert parsed["correction"]["rung_achieved"] == 2
    # Familia fora da taxonomia e rung fora da faixa sao DESCARTADOS
    # (nao derrubam o payload).
    fora = tutor.parse_tutor_payload(
        json.dumps(
            {
                "reply_en": "Hi.",
                "correction": {
                    "corrected": "Hi.",
                    "explanation_pt": "x",
                    "family": "familia_inexistente",
                    "rung_achieved": 99,
                },
            }
        )
    )
    assert "family" not in fora["correction"]
    assert "rung_achieved" not in fora["correction"]


def test_turno_real_com_correction_incompleta_nao_perde_o_turno(
    client, mock_llm, monkeypatch
):
    """(5) No TURNO REAL (HTTP + mock), uma `correction` sem
    `explanation_pt` preserva o reply do aluno e custa 1 chamada
    (sem retry)."""
    _register(client)
    monkeypatch.setattr(
        tutor,
        "_call_llm_once",
        lambda messages: json.dumps(
            {"reply_en": "I went yesterday.", "correction": {"corrected": "I went yesterday."}}
        ),
    )
    antes = mock_llm.request_count
    resp = client.post("/api/chat", json={"message_en": "I go yesterday"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["reply_en"] == "I went yesterday."
    assert body["correction"] is not None
    assert body["correction"]["corrected"] == "I went yesterday."
    assert body["correction"]["explanation_pt"].strip()
    # Nenhuma chamada extra ao LLM (o mock nao foi acionado).
    assert mock_llm.request_count == antes


# ------------------------------------------------------- (7) fallback


def test_fallback_amigavel_nao_e_json_cru(client, mock_llm):
    """(7) Payload totalmente malformado -> fallback AMIGAVEL de
    `call_tutor_llm` (NUNCA o JSON cru), com 200 e `correction` None."""
    _register(client)
    mock_llm.set_mode("invalid_always")
    resp = client.post("/api/chat", json={"message_en": "Hello there"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert mock_llm.request_count == 2  # tentou + 1 retry
    assert body["reply_en"] == tutor.FALLBACK_AMIGAVEL
    assert mock_llm_server.GARBAGE not in body["reply_en"]
    assert body["correction"] is None
    assert body["new_vocab"] == []


def test_fallback_amigavel_persiste_o_texto_amigavel(client, mock_llm):
    """O texto amigavel tambem e o que fica PERSISTIDO (o turno nao se
    perde e o aluno nao ve lixo cru no historico)."""
    _register(client)
    mock_llm.set_mode("invalid_always")
    resp = client.post("/api/chat", json={"message_en": "Hello there"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    msgs = client.get(f"/api/sessions/{body['session_id']}/messages").json()
    assert msgs[1]["text_en"] == tutor.FALLBACK_AMIGAVEL
    assert mock_llm_server.GARBAGE not in msgs[1]["text_en"]


# ------------------------------------------------------- (8) teto do vocab


def test_new_vocab_teto_em_python(client, mock_llm, monkeypatch):
    """(8) `new_vocab` com 7 itens no payload -> SO 3 sao persistidos
    (o teto real e em Python, `SRS_LLM_NEW_VOCAB_CAP`)."""
    _register(client)
    palavras = [
        {"en": f"word{i}", "pt": f"palavra{i}", "example_en": "An example."}
        for i in range(1, 8)
    ]
    monkeypatch.setattr(
        tutor,
        "_call_llm_once",
        lambda messages: json.dumps(
            {"reply_en": "Nice words!", "correction": None, "new_vocab": palavras}
        ),
    )
    resp = client.post("/api/chat", json={"message_en": "Hello there"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert len(body["new_vocab"]) == tutor.SRS_LLM_NEW_VOCAB_CAP == 3
    # Persistidos: so 3 no SRS.
    due = client.get("/api/vocab/due").json()
    assert len(due) == 3


def test_parse_new_vocab_cap_no_teto():
    """O teto vale no parse tambem (o payload nao carrega 7 palavras)."""
    palavras = [{"en": f"word{i}", "pt": "x", "example_en": "y"} for i in range(1, 8)]
    parsed = tutor.parse_tutor_payload(
        json.dumps({"reply_en": "Hi!", "new_vocab": palavras})
    )
    assert len(parsed["new_vocab"]) == tutor.SRS_LLM_NEW_VOCAB_CAP


# ------------------------------------------------- (9) level_suggestion


def test_level_suggestion_nunca_muda_o_nivel(client, mock_llm, monkeypatch):
    """(9) `level_suggestion='C1'` no payload -> `level_suggestion_applied
    == False` e `user_learning.nivel` INALTERADO."""
    _register(client)
    db.set_user_learning(1, nivel="A1")
    monkeypatch.setattr(
        tutor,
        "_call_llm_once",
        lambda messages: json.dumps(
            {"reply_en": "Great!", "correction": None, "level_suggestion": "C1"}
        ),
    )
    resp = client.post("/api/chat", json={"message_en": "Hello there"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["level_suggestion"] == "C1"
    assert body["level_suggestion_applied"] is False
    row = db.get_user_learning(1)
    assert dict(row)["nivel"] == "A1"


# ----------------------------------------------------- parse: 2 turnos


def test_parse_nao_guarda_estado_entre_chamadas():
    """(stale_state) O parse nao guarda estado: 2 payloads consecutivos
    nao se contaminam (uma correcao com `explanation_pt` nao 'cola' na
    seguinte, e vice-versa)."""
    primeiro = tutor.parse_tutor_payload(
        json.dumps(
            {
                "reply_en": "One.",
                "correction": {
                    "corrected": "Two.",
                    "explanation_pt": "explicacao completa",
                    "family": "preposicao",
                    "rung_achieved": 3,
                },
            }
        )
    )
    segundo = tutor.parse_tutor_payload(
        json.dumps({"reply_en": "Tres.", "correction": {"corrected": "Quatro."}})
    )
    assert primeiro["correction"]["explanation_pt"] == "explicacao completa"
    assert primeiro["correction"]["family"] == "preposicao"
    # O segundo NAO herda nada do primeiro.
    assert "family" not in segundo["correction"]
    assert "rung_achieved" not in segundo["correction"]
    assert segundo["correction"]["explanation_pt"] != "explicacao completa"
    assert segundo["reply_en"] == "Tres."
