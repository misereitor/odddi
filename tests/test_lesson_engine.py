"""Testes do motor de micro-aula e insistencia da Professora Mia."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
from fastapi.testclient import TestClient

from app import auth, db, lesson_engine, tutor
from app.main import app


@pytest.fixture()
def db_file(tmp_path, monkeypatch):
    path = tmp_path / "lesson_engine.db"
    monkeypatch.setenv("DB_PATH", str(path))
    monkeypatch.setenv("ALLOW_REGISTRATION", "1")
    monkeypatch.setenv("LLM_WARMUP", "0")
    monkeypatch.setenv("TTS_CACHE_DIR", str(tmp_path / "tts-cache"))
    db.init_db()
    auth.reset_rate_limits()
    yield path


@pytest.fixture()
def logged_client(db_file):
    with TestClient(app) as c:
        resp = c.post(
            "/api/auth/register",
            json={"nome": "Carlos", "email": "carlos@example.com", "senha": "senha-forte-1"},
        )
        assert resp.status_code == 201, resp.text
        yield c


# ---------------------------------------------------------------------------
# Testes unitarios deterministicos: evaluate_drill e pediu_passar
# ---------------------------------------------------------------------------


def test_evaluate_drill_exact_and_contraction_equivalence():
    res1 = lesson_engine.evaluate_drill("I'm fine, and you?", "I'm fine, and you?")
    assert res1["passed"] is True
    assert res1["status"] == "passed"
    assert res1["missing_words"] == []

    res2 = lesson_engine.evaluate_drill("I'm fine, and you?", "I am fine and you")
    assert res2["passed"] is True
    assert res2["status"] == "passed"
    assert res2["missing_words"] == []


def test_evaluate_drill_rejects_partial_wrong_or_portuguese():
    wrong = lesson_engine.evaluate_drill("I'm fine, and you?", "I find in you")
    assert wrong["passed"] is False
    assert wrong["skipped"] is False
    assert "fine" in wrong["missing_words"]
    assert "and" in wrong["missing_words"]

    pt = lesson_engine.evaluate_drill("Thank you very much.", "obrigado")
    assert pt["passed"] is False
    assert pt["status"] == "retry"


def test_evaluate_drill_tolera_gagueira_hesitacao_e_letra_engolida():
    """A transcricao e literal, mas a avaliacao nao pune ruido de fala/STT."""
    assert lesson_engine.evaluate_drill(
        "I come home in the evening.",
        "I I come h-home in the evening",
    )["passed"] is True
    assert lesson_engine.evaluate_drill(
        "I come home in the evening.",
        "uh I come ome in the evening",
    )["passed"] is True
    # Continua reprovando quem disse outra coisa.
    assert lesson_engine.evaluate_drill(
        "I come home in the evening.",
        "I go to rock",
    )["passed"] is False


def test_evaluate_drill_trata_numero_em_digito_e_por_extenso_como_iguais():
    """O STT pode escrever 6 ou six; isso nunca e' erro do aluno."""
    assert lesson_engine.evaluate_drill("I wake up at six.", "I wake up at 6")["passed"] is True
    assert lesson_engine.evaluate_drill("I have 2 brothers.", "I have two brothers")["passed"] is True
    # Número diferente continua reprovando.
    assert lesson_engine.evaluate_drill("I wake up at six.", "I wake up at 7")["passed"] is False


@pytest.mark.parametrize(
    "msg",
    [
        "pode passar",
        "Pode passar, por favor",
        "pula essa",
        "próximo",
        "Próxima frase",
        "skip",
        "vamos continuar",
        "next",
    ],
)
def test_pediu_passar_positive(msg):
    assert lesson_engine.pediu_passar(msg) is True


@pytest.mark.parametrize(
    "msg",
    [
        "I passed the test yesterday",
        "Hello, how are you?",
        "I'm fine, and you?",
        "I want to learn the next rule later",
    ],
)
def test_pediu_passar_negative_no_false_positives(msg):
    assert lesson_engine.pediu_passar(msg) is False


# ---------------------------------------------------------------------------
# Fluxo completo POST /api/chat com insistencia real do servidor
# ---------------------------------------------------------------------------


def test_chat_teacher_insists_until_pass_or_skip(logged_client, monkeypatch):
    seen_prompts = []
    # Respostas simuladas onde o LLM tenta inclusive mudar o alvo no turno 2,
    # provando que o servidor NAO deixa avançar quando must_insist=True.
    scripted = [
        {
            "reply_en": "Hello! Let's start with a key greeting.",
            "reply_pt": "Olá! Vamos começar pela base. Repita em voz alta:",
            "phrase_en": {"en": "I'm fine, and you?", "pt": "Estou bem, e você?"},
            "correction": None,
            "repeat_en": None,
            "target_en": "I'm fine, and you?",
            "lesson_stage": "drill_repeat",
            "new_vocab": [],
            "level_suggestion": "A1",
            "mood": "happy",
            "gesture": "handup",
        },
        {
            "reply_en": "Almost! Say 'I am fine, and you?'.",
            "reply_pt": "Quase lá! Faltou o 'fine' e o 'and'. Tente repetir exatamente:",
            "phrase_en": {"en": "Where are you from?", "pt": "De onde você é?"},  # LLM tentando escapar
            "correction": {
                "original": "I find in you",
                "corrected": "I'm fine, and you?",
                "explanation_pt": "Use 'fine' (bem) e 'and you' (e você).",
            },
            "repeat_en": "I'm fine, and you?",
            "target_en": "Where are you from?",  # servidor deve sobrescrever!
            "lesson_stage": "practice",
            "new_vocab": [],
            "level_suggestion": "A1",
            "mood": "neutral",
            "gesture": "index",
        },
        {
            "reply_en": "No problem, let's move on!",
            "reply_pt": "Tudo bem, vamos avançar! Agora diga onde você mora:",
            "phrase_en": {"en": "I live in Brazil.", "pt": "Eu moro no Brasil."},
            "correction": None,
            "repeat_en": None,
            "target_en": "I live in Brazil.",
            "lesson_stage": "drill_repeat",
            "new_vocab": [],
            "level_suggestion": "A1",
            "mood": "happy",
            "gesture": "ok",
        },
        {
            "reply_en": "Great job!",
            "reply_pt": "Perfeito! Você falou certinho. Agora me responda usando outra cidade:",
            "phrase_en": {"en": "Where do you live?", "pt": "Onde você mora?"},
            "correction": None,
            "repeat_en": None,
            "target_en": "Where do you live?",
            "lesson_stage": "practice",
            "new_vocab": [],
            "level_suggestion": "A1",
            "mood": "love",
            "gesture": "thumbup",
        },
    ]

    def fake_llm(messages):
        seen_prompts.append(messages[0]["content"])
        return json.dumps(scripted[len(seen_prompts) - 1], ensure_ascii=False)

    monkeypatch.setattr(tutor, "_call_llm_once", fake_llm)

    # 1. Abertura de aula guiada (sem topic/scenario funciona com lesson_type)
    r1 = logged_client.post(
        "/api/chat",
        json={"message_en": "", "opening": True, "lesson_type": "aula"},
    )
    assert r1.status_code == 200, r1.text
    b1 = r1.json()
    sid = b1["session_id"]
    assert b1["lesson_type"] == "aula"
    assert b1["target_en"] == "I'm fine, and you?"
    assert b1["must_insist"] is False
    assert "private English teacher" in seen_prompts[0]
    assert "NOT a casual friend" in seen_prompts[0]
    assert "PRONUNCIATION & EXAMPLE INTEGRITY" in seen_prompts[0]
    assert "NEVER invent gibberish" in seen_prompts[0]
    assert "NO SPEED META-COMMENT" in seen_prompts[0]
    assert "voice_style:" in seen_prompts[0]
    assert "never speak or write style tags" in seen_prompts[0]
    assert "voice_style" in seen_prompts[0]
    assert "voice_direction:" in seen_prompts[0]
    assert "Quiet, measured narration" in seen_prompts[0]
    assert "Gradually building energy" in seen_prompts[0]

    # 2. Aluno erra ("I find in you"): Mia DEVE insistir e manter o target anterior
    r2 = logged_client.post(
        "/api/chat",
        json={"session_id": sid, "message_en": "I find in you"},
    )
    assert r2.status_code == 200, r2.text
    b2 = r2.json()
    assert b2["must_insist"] is True
    assert b2["attempts_on_target"] == 1
    assert b2["target_en"] == "I'm fine, and you?"
    assert b2["drill_result"]["passed"] is False
    assert "MANDATORY TEACHER INSISTENCE RULE" in seen_prompts[1]

    # 3. Aluno pede explicitamente para passar ("pode passar") -> avança!
    r3 = logged_client.post(
        "/api/chat",
        json={"session_id": sid, "message_en": "pode passar"},
    )
    assert r3.status_code == 200, r3.text
    b3 = r3.json()
    assert b3["must_insist"] is False
    assert b3["drill_result"]["skipped"] is True
    assert b3["target_en"] == "I live in Brazil."
    assert "STUDENT REQUESTED SKIP" in seen_prompts[2]

    # 4. Aluno acerta o novo alvo -> avança!
    r4 = logged_client.post(
        "/api/chat",
        json={"session_id": sid, "message_en": "I live in Brazil"},
    )
    assert r4.status_code == 200, r4.text
    b4 = r4.json()
    assert b4["must_insist"] is False
    assert b4["drill_result"]["passed"] is True
    assert b4["target_en"] == "Where do you live?"
    assert "DRILL PASSED" in seen_prompts[3]


def test_invalid_lesson_type_returns_422(logged_client):
    resp = logged_client.post(
        "/api/chat",
        json={"message_en": "", "opening": True, "lesson_type": "batepapo_invalido"},
    )
    assert resp.status_code == 422
    assert "Tipo de aula não reconhecido" in resp.text


def test_voice_resume_existing_session_calls_llm_dynamically(logged_client, monkeypatch):
    seen_prompts = []
    seen_last_user = []

    def fake_llm(messages):
        seen_prompts.append(messages[0]["content"])
        seen_last_user.append(messages[-1]["content"])
        if len(seen_prompts) == 1:
            return json.dumps(
                {
                    "reply_en": None,
                    "reply_pt": "Vamos praticar! Repita em voz alta:",
                    "phrase_en": {"en": "I wake up at seven.", "pt": "Eu acordo às sete."},
                    "correction": None,
                    "repeat_en": None,
                    "target_en": "I wake up at seven.",
                    "lesson_stage": "drill_repeat",
                    "new_vocab": [],
                    "level_suggestion": "A1",
                },
                ensure_ascii=False,
            )
        return json.dumps(
            {
                "reply_en": None,
                "reply_pt": "Que bom te ver de volta! Vamos retomar de onde paramos:",
                "phrase_en": {"en": "I wake up at seven.", "pt": "Eu acordo às sete."},
                "correction": None,
                "repeat_en": None,
                "target_en": "I wake up at seven.",
                "lesson_stage": "drill_repeat",
                "new_vocab": [],
                "level_suggestion": "A1",
            },
            ensure_ascii=False,
        )

    monkeypatch.setattr(tutor, "_call_llm_once", fake_llm)
    r1 = logged_client.post(
        "/api/chat",
        json={"message_en": "", "opening": True, "lesson_type": "repeticao"},
    )
    assert r1.status_code == 200
    sid = r1.json()["session_id"]

    r2 = logged_client.post(
        "/api/chat",
        json={"session_id": sid, "message_en": "", "opening": True, "lesson_type": "repeticao"},
    )
    assert r2.status_code == 200, r2.text
    b2 = r2.json()
    assert b2["session_id"] == sid
    assert b2["user_message_id"] is None
    assert b2["lesson_type"] == "repeticao"
    assert b2["target_en"] == "I wake up at seven."
    assert "VOICE RESUME" in seen_prompts[1]
    assert "Resume the voice lesson now" in seen_last_user[1]


def test_llm_json_mode_and_reasoning_max_tokens_with_400_fallback(monkeypatch):
    from app import llm

    captured = []

    def fake_post_json(url, payload, headers, timeout):
        captured.append(json.loads(json.dumps(payload)))
        if "response_format" in payload:
            raise llm.LLMConnectionError("HTTP 400 do provedor LLM")
        return {"choices": [{"message": {"content": '{"reply_en":"Hi"}'}}]}

    monkeypatch.setenv("LLM_PROVIDER", "xkiro")
    monkeypatch.setenv("XKIRO_API_KEY", "sk-fake-xkiro")
    monkeypatch.setenv("TUTOR_MODEL", "z-ai/glm-5.3-flash-free")
    monkeypatch.delenv("LLM_REASONING_EFFORT", raising=False)
    monkeypatch.setattr(llm, "_post_json", fake_post_json)

    out = llm.call_llm_chat(
        [{"role": "user", "content": "Hello"}],
        max_tokens=1024,
        json_mode=True,
    )
    assert out == '{"reply_en":"Hi"}'
    assert len(captured) == 3  # 1: reasoning+json_mode -> 2: sem reasoning -> 3: sem response_format
    assert captured[0]["max_tokens"] >= 2048
    assert captured[0]["reasoning_effort"] == "low"
    assert captured[0]["response_format"] == {"type": "json_object"}
    assert "response_format" not in captured[2]


def test_history_uses_valid_json_and_salvage_plain_prose(logged_client, monkeypatch):
    seen_histories = []

    def fake_llm(messages):
        seen_histories.append([m for m in messages if m["role"] == "assistant"])
        if len(seen_histories) == 1:
            return json.dumps(
                {
                    "reply_en": None,
                    "reply_pt": "Vamos praticar! Repita:",
                    "phrase_en": {"en": "Thank you very much.", "pt": "Muito obrigado."},
                    "correction": None,
                    "repeat_en": None,
                    "target_en": "Thank you very much.",
                    "lesson_stage": "drill_repeat",
                    "new_vocab": [],
                    "level_suggestion": "A1",
                },
                ensure_ascii=False,
            )
        return "Muito bem! Agora repita comigo em voz alta: “You’re welcome.”"

    monkeypatch.setattr(tutor, "_call_llm_once", fake_llm)
    r1 = logged_client.post(
        "/api/chat",
        json={"message_en": "", "opening": True, "lesson_type": "repeticao"},
    )
    assert r1.status_code == 200
    sid = r1.json()["session_id"]

    r2 = logged_client.post(
        "/api/chat",
        json={"session_id": sid, "message_en": "Thank you very much."},
    )
    assert r2.status_code == 200, r2.text
    b2 = r2.json()
    assert seen_histories[1], "historico de assistant deve ser enviado"
    parsed_hist = json.loads(seen_histories[1][0]["content"])
    assert parsed_hist["reply_pt"] == "Vamos praticar! Repita:"
    assert b2["reply_pt"] == "Muito bem! Agora repita comigo em voz alta: “You’re welcome.”"
    assert b2["target_en"] == "You’re welcome."

    assert tutor._salvage_plain_prose("THIS IS NOT JSON AT ALL {{{") is None
    assert tutor._salvage_plain_prose('{"reply_en": "broken') is None


def test_en_speech_speed_on_request_or_mistake(logged_client, monkeypatch):
    assert lesson_engine.detect_speed_request("fala mais devagar") == 0.75
    assert lesson_engine.detect_speed_request("bem devagar por favor") == 0.68
    assert lesson_engine.detect_speed_request("pode falar normal") == 1.0
    assert lesson_engine.detect_speed_request("Hello, how are you?") is None

    def fake_llm(messages):
        return json.dumps(
            {
                "reply_en": None,
                "reply_pt": "Claro! Ouça com atenção e repita:",
                "phrase_en": {"en": "I get up at seven.", "pt": "Eu levanto às sete."},
                "correction": None,
                "repeat_en": None,
                "target_en": "I get up at seven.",
                "lesson_stage": "drill_repeat",
                "new_vocab": [],
                "level_suggestion": "A1",
            },
            ensure_ascii=False,
        )

    monkeypatch.setattr(tutor, "_call_llm_once", fake_llm)
    r1 = logged_client.post(
        "/api/chat",
        json={"message_en": "", "opening": True, "lesson_type": "aula"},
    )
    sid = r1.json()["session_id"]
    assert r1.json()["en_speech_speed"] is None
    assert r1.json()["pt_speech_speed"] is None
    assert r1.json()["requested_speech_speed"] is None

    # Erro -> a correcao nao forca mais lentidao automatica.
    r2 = logged_client.post(
        "/api/chat",
        json={"session_id": sid, "message_en": "wrong words"},
    )
    assert r2.json()["must_insist"] is True
    assert r2.json()["en_speech_speed"] is None
    assert r2.json()["pt_speech_speed"] is None

    # Pedido explicito -> 0.75 nos DOIS idiomas; comando de ritmo nao conta
    # como erro de repeticao nem muda o alvo ativo.
    r3 = logged_client.post(
        "/api/chat",
        json={"session_id": sid, "message_en": "fala mais devagar"},
    )
    body3 = r3.json()
    assert body3["en_speech_speed"] == 0.75
    assert body3["pt_speech_speed"] == 0.75
    assert body3["requested_speech_speed"] == 0.75
    assert body3["must_insist"] is False
    assert body3["target_en"] == "I get up at seven."
    assert body3["phrase_en"]["en"] == body3["target_en"]


def test_phrase_en_and_target_en_are_single_source(logged_client, monkeypatch):
    def fake_llm(messages):
        return json.dumps(
            {
                "reply_en": None,
                "reply_pt": "Bom dia! Repita:",
                "phrase_en": {"en": "Good morning.", "pt": "Bom dia."},
                "correction": None,
                "repeat_en": None,
                "target_en": "Hello, my friend.",
                "lesson_stage": "drill_repeat",
                "new_vocab": [],
                "level_suggestion": "A1",
            },
            ensure_ascii=False,
        )

    monkeypatch.setattr(tutor, "_call_llm_once", fake_llm)
    r1 = logged_client.post(
        "/api/chat",
        json={"message_en": "", "opening": True, "lesson_type": "aula"},
    )
    body = r1.json()
    assert body["phrase_en"]["en"] == "Good morning."
    assert body["target_en"] == "Good morning."


def test_speech_metrics_in_chat_prompt_and_stt_headers(logged_client, monkeypatch, tmp_path):
    import struct
    import wave
    from app import stt

    wav = tmp_path / "sample_speech.wav"
    rate = 16000
    # 0.2s silencio + 0.8s tom + 0.2s silencio = 1.2s total, ~0.8s ativo
    silence = b"\x00\x00" * int(rate * 0.2)
    tone = struct.pack("<h", 6000) * int(rate * 0.8)
    with wave.open(str(wav), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(silence + tone + silence)

    metrics = stt.measure_speech_metrics(str(wav), "I get dressed at eit")
    assert metrics["duration_sec"] == pytest.approx(1.2, abs=0.05)
    assert 0.75 <= metrics["active_sec"] <= 0.85
    assert metrics["word_count"] == 5
    assert metrics["pace"] == "fast"

    seen_prompts = []

    def fake_llm(messages):
        seen_prompts.append(messages[0]["content"])
        return json.dumps(
            {
                "reply_en": None,
                "reply_pt": "Em 'eight', o 'gh' é mudo!",
                "phrase_en": {"en": "I get dressed at eight.", "pt": "Eu me visto às oito."},
                "correction": None,
                "repeat_en": None,
                "target_en": "I get dressed at eight.",
                "lesson_stage": "drill_repeat",
                "new_vocab": [],
                "level_suggestion": "A1",
            },
            ensure_ascii=False,
        )

    monkeypatch.setattr(tutor, "_call_llm_once", fake_llm)
    r1 = logged_client.post(
        "/api/chat",
        json={"message_en": "", "opening": True, "lesson_type": "aula"},
    )
    sid = r1.json()["session_id"]

    r2 = logged_client.post(
        "/api/chat",
        json={
            "session_id": sid,
            "message_en": "I get dressed at eit",
            "speech_metrics": metrics,
        },
    )
    assert r2.status_code == 200
    assert "SPEECH ACOUSTICS & DELIVERY DATA" in seen_prompts[1]
    assert "pace='fast'" in seen_prompts[1]
    assert "PHONETICS & SPELLING COACH" in seen_prompts[1]
