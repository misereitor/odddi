"""Tutor conversacional + plano CEFR (Todo 4, plano l.129-137).

Contratos (governados pelo plano):

(a) Persona: tutora de conversa em ingles simples no nivel do aluno.
    Nome configuravel via env TUTOR_NAME (default "Mia"). Corrige SEM
    interromper a conversa e explica o erro em PT-BR (1-3 frases, nunca
    aula longa de gramatica). reply_en NUNCA em portugues; PT so vai
    nos campos pt (correction.explanation_pt, new_vocab[].pt).

(b) LLM client stdlib (urllib, sem dependencia nova): POST
    {LLM_BASE_URL:-http://llm:11434}/api/chat com
    {model: {TUTOR_MODEL:-gemma4:12b}, messages: [...], stream: false,
     think: false, options: {num_predict: 1024}} (latencia R1, medido)
    (shape Ollama; ver docs/model-decision.md). A `content` da resposta
    deve ser JSON estrito:
    {"reply_en": str,
     "correction": {"original": str|null, "corrected": str,
                    "explanation_pt": str} | null,
     "new_vocab": [{"en","pt","example_en"}],
     "level_suggestion": "A1..C1"}
    JSON invalido = 1 retry curto re-perguntando JSON estrito. Persistindo
    o erro: fallback seguro — reply_en = texto cru (strip), correction
    null, new_vocab []. NUNCA 500 por saida invalida do LLM.
    Erro de conexao/timeout (60s) com o LLM: como nao ha texto algum p/
    virar fallback, a rota responde 502 com detalhe em PT-BR (decisao
    documentada aqui; e o unico caminho 5xx do chat) e NADA e salvo.

(c) Placement deterministico sobre app/curriculum.json (8 tarefas):
    choice exata = 1; written = 1 se >= metade das keywords (lower)
    aparecem na resposta, senao 0. Bandas score 0-8:
    A1: 0-1, A2: 2-3, B1: 4-5, B2: 6, C1: 7-8.
    POST /api/learning/placement grava user_learning; o aluno pode
    ajustar com PATCH /api/learning/level (nivel invalido = 422).
    Sem placement, o default DOCUMENTADO e A1 (path/chat) — nenhum
    outro nivel e inventado; level_suggestion do LLM nunca muda o
    nivel salvo sozinho.

(d) Trilha: GET /api/learning/path devolve as unidades do nivel do
    aluno (curriculum.json) com status sequencial derivado da ultima
    attempt de cada unidade (record_attempt, Todo 5): concluida se a
    ultima attempt tem acertos >= total > 0; a primeira unidade nao
    concluida e em_andamento; as demais, bloqueada.

(e) POST /api/chat {session_id?, message_en, lesson_unit_id?}:
    valida sessao do proprio user (outro user = 404, anti-enumeracao)
    ou cria sessao com titulo = primeiros 40 chars da mensagem;
    lesson_unit_id inexistente no curriculum = 422. Monta o prompt com
    persona + nivel + unidade atual (se dada) + ultimas 10 mensagens
    da sessao (EN) + ate 10 palavras SRS vencidas (get_due_vocab) com
    instrucao de usar 2-3 naturalmente. Salva msg do aluno + msg da
    tutora (correction_json e text_pt_explicacao na msg da tutora) e
    grava new_vocab automaticamente via upsert_vocab (dedup Todo 5).
    SSE: com `Accept: text/event-stream`, emite eventos `token`
    palavra-a-palavra do reply_en e um evento final `done` cujo payload
    e IDENTICO ao JSON do caminho nao-streaming. As mensagens sao
    salvas ANTES de streamar — os dois caminhos persistem igual.
"""

import json
import os
import re
import urllib.error
import urllib.request
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field, field_validator

from app import db
from app.auth import get_current_user

router = APIRouter(prefix="/api", tags=["tutor"])

LEVELS = ("A1", "A2", "B1", "B2", "C1")
DEFAULT_LEVEL = "A1"  # default documentado sem placement (plano l.130)
DEFAULT_META_DIA_MIN = 15
LLM_TIMEOUT_SECONDS = 60
# Latencia (R1): gemma4 pensando consome a geracao inteira medido (905
# tokens / ~24s no probe direto vs 156 / ~4s com think desligado) sem
# melhorar o JSON do tutor. O teto e so anti-runaway em 1024: 512 ja
# truncou 1 de 6 chats reais (fallback em JSON cru); respostas uteis
# param sozinhas em ~150-400 tokens, entao 1024 nao custa tempo.
LLM_NUM_PREDICT = 1024

_CURRICULUM_PATH = Path(__file__).resolve().parent / "curriculum.json"
CURRICULUM = json.loads(_CURRICULUM_PATH.read_text(encoding="utf-8"))
PLACEMENT_TASKS = CURRICULUM["placement"]
UNITS_BY_LEVEL = CURRICULUM["units"]
_ALL_UNITS = {
    unit["id"]: unit
    for units in UNITS_BY_LEVEL.values()
    for unit in units
}

# R3: catalogo fixo de cenarios da conversa guiada (ids ASCII).
# titulo_pt vai p/ a UI; goal_en entra no prompt como objetivo do
# cenario. Cenário fora do catalogo = 422 (nunca prompt livre de id).
SCENARIOS = {
    "entrevista": {
        "titulo_pt": "entrevista de emprego",
        "goal_en": (
            "practise a job interview in English: introduce yourself, "
            "talk about your experience and answer interview questions"
        ),
    },
    "restaurante": {
        "titulo_pt": "restaurante",
        "goal_en": (
            "practise being at a restaurant in English: read the menu, "
            "order food and ask the waiter questions"
        ),
    },
    "viagem": {
        "titulo_pt": "viagem",
        "goal_en": (
            "practise travelling in English: transport, places to visit "
            "and asking for directions"
        ),
    },
    "apresentacao": {
        "titulo_pt": "apresentação pessoal",
        "goal_en": (
            "practise introducing yourself in English: who you are, "
            "where you live and what you like"
        ),
    },
    "compras": {
        "titulo_pt": "compras",
        "goal_en": (
            "practise shopping in English: ask prices, sizes and "
            "pay at the counter"
        ),
    },
    "hotel": {
        "titulo_pt": "hotel",
        "goal_en": (
            "practise checking in at a hotel in English: reservation, "
            "room questions and check-out"
        ),
    },
}

# R3: banco de frases p/ pratica (GET /api/learning/phrases).
# level_tag A1..B2; a rota filtra nivel do aluno <= banda+1.
PHRASE_BANK = [
    ("Hello, my name is Ana.", "Olá, meu nome é Ana.", "A1"),
    ("I would like some water, please.", "Eu gostaria de um pouco de água, por favor.", "A1"),
    ("Where is the bathroom?", "Onde fica o banheiro?", "A1"),
    ("Thank you very much.", "Muito obrigado.", "A1"),
    ("Yesterday I went to the beach.", "Ontem eu fui à praia.", "A2"),
    ("How much does this cost?", "Quanto custa isto?", "A2"),
    ("I usually wake up at six.", "Eu geralmente acordo às seis.", "A2"),
    ("Can I pay by card?", "Posso pagar com cartão?", "A2"),
    ("I have been learning English for two years.", "Tenho aprendido inglês há dois anos.", "B1"),
    ("Although I was tired, I finished the work.", "Embora eu estivesse cansado, terminei o trabalho.", "B1"),
    ("However, the evidence is not convincing.", "No entanto, a evidência não é convincente.", "B2"),
    ("Therefore, I disagree with his argument.", "Portanto, eu discordo do argumento dele.", "B2"),
]

# Bandas de score do placement (deterministico; ver docstring do modulo).
PLACEMENT_BANDS = (
    (0, 1, "A1"),
    (2, 3, "A2"),
    (4, 5, "B1"),
    (6, 6, "B2"),
    (7, 8, "C1"),
)


def tutor_name() -> str:
    return os.environ.get("TUTOR_NAME", "Mia") or "Mia"


def llm_base_url() -> str:
    return os.environ.get("LLM_BASE_URL", "http://llm:11434").rstrip("/")


def tutor_model() -> str:
    return os.environ.get("TUTOR_MODEL", "gemma4:12b") or "gemma4:12b"


class LLMConnectionError(Exception):
    """LLM fora do ar/timeout: sem texto p/ fallback -> rota responde 502."""


def _call_llm_once(messages) -> str:
    """1 POST Ollama /api/chat; devolve a content (str) da resposta."""
    payload = {
        "model": tutor_model(),
        "messages": messages,
        "stream": False,
        "think": False,
        "options": {"num_predict": LLM_NUM_PREDICT},
    }
    req = urllib.request.Request(
        llm_base_url() + "/api/chat",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=LLM_TIMEOUT_SECONDS) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        raise LLMConnectionError(str(exc)) from exc
    # Shape Ollama: {"message": {"content": "..."}}. Tolerancia minima a
    # variantes (content no topo / choices) nao muda o contrato de saida.
    if isinstance(body, dict):
        msg = body.get("message")
        if isinstance(msg, dict) and isinstance(msg.get("content"), str):
            return msg["content"]
        if isinstance(body.get("content"), str):
            return body["content"]
        choices = body.get("choices") or []
        if choices and isinstance(choices[0], dict):
            m = choices[0].get("message") or {}
            if isinstance(m.get("content"), str):
                return m["content"]
    raise LLMConnectionError("resposta do LLM em formato inesperado")


def _extract_json_object(raw: str):
    """dict parseado de `raw`, ou None. Aceita JSON puro, cercado por
    ```json ... ``` ou por texto ao redor das chaves (LLMs reais fazem
    isso); lixo sem objeto JSON continua invalido -> retry/fallback."""
    if not isinstance(raw, str) or not raw.strip():
        return None
    candidates = [raw.strip()]
    fenced = re.search(r"```(?:json)?\s*(.*?)```", raw, re.DOTALL | re.IGNORECASE)
    if fenced:
        candidates.append(fenced.group(1).strip())
    start, end = raw.find("{"), raw.rfind("}")
    if start >= 0 and end > start:
        candidates.append(raw[start : end + 1])
    for cand in candidates:
        try:
            parsed = json.loads(cand)
        except ValueError:
            continue
        if isinstance(parsed, dict):
            return parsed
    return None


def parse_tutor_payload(raw: str):
    """Valida a saida do LLM no schema do plano; None se invalida.

    Regras: reply_en str nao-vazia (strip); correction null ou dict com
    corrected/explanation_pt str (original None/str); new_vocab lista —
    itens invalidos sao descartados (nunca quebram o chat);
    level_suggestion ausente vira None (e ignorado: nao muda o nivel).
    """
    obj = _extract_json_object(raw)
    if obj is None:
        return None
    reply_en = obj.get("reply_en")
    if not isinstance(reply_en, str) or not reply_en.strip():
        return None
    correction = obj.get("correction")
    if correction is not None:
        if not isinstance(correction, dict):
            return None
        corrected = correction.get("corrected")
        explanation_pt = correction.get("explanation_pt")
        if not isinstance(corrected, str) or not corrected.strip():
            return None
        if not isinstance(explanation_pt, str) or not explanation_pt.strip():
            return None
        original = correction.get("original")
        if original is not None and not isinstance(original, str):
            original = str(original)
        correction = {
            "original": original,
            "corrected": corrected.strip(),
            "explanation_pt": explanation_pt.strip(),
        }
    new_vocab = []
    raw_vocab = obj.get("new_vocab")
    if isinstance(raw_vocab, list):
        for item in raw_vocab:
            if not isinstance(item, dict):
                continue
            en = item.get("en")
            if not isinstance(en, str) or not en.strip():
                continue
            new_vocab.append(
                {
                    "en": en.strip(),
                    "pt": item.get("pt") if isinstance(item.get("pt"), str) else "",
                    "example_en": (
                        item.get("example_en")
                        if isinstance(item.get("example_en"), str)
                        else ""
                    ),
                }
            )
    level_suggestion = obj.get("level_suggestion")
    if level_suggestion not in LEVELS:
        level_suggestion = None
    # R3 (aditivo, tolerante): repeat_en so existe quando houve
    # correcao; ausente/nao-string/vazia ou sem correcao vira None.
    repeat_en = obj.get("repeat_en")
    if correction is None or not isinstance(repeat_en, str) or not repeat_en.strip():
        repeat_en = None
    else:
        repeat_en = repeat_en.strip()
    return {
        "reply_en": reply_en.strip(),
        "correction": correction,
        "new_vocab": new_vocab,
        "level_suggestion": level_suggestion,
        "repeat_en": repeat_en,
    }


def call_tutor_llm(messages):
    """LLM com 1 retry em JSON invalido. Devolve payload validado.

    - JSON valido (1a ou 2a chamada): payload do schema.
    - Invalido nas 2: fallback texto puro — reply_en = texto cru da
      ultima resposta (strip; se vazio, frase generica em EN),
      correction null, new_vocab []. Nunca excecao por invalido.
    - LLMConnectionError propaga (rota -> 502).
    """
    raw = _call_llm_once(messages)
    parsed = parse_tutor_payload(raw)
    if parsed is not None:
        return parsed
    retry_messages = messages + [
        {"role": "assistant", "content": raw},
        {
            "role": "system",
            "content": (
                "Your last reply was not valid JSON. Reply again with "
                "ONLY a single valid JSON object in exactly this shape: "
                '{"reply_en": string, "correction": {"original": string|null,'
                ' "corrected": string, "explanation_pt": string} or null,'
                ' "repeat_en": string|null,'
                ' "new_vocab": [{"en": string, "pt": string,'
                ' "example_en": string}], "level_suggestion": "A1"}'
            ),
        },
    ]
    raw2 = _call_llm_once(retry_messages)
    parsed2 = parse_tutor_payload(raw2)
    if parsed2 is not None:
        return parsed2
    fallback_text = raw2.strip() if isinstance(raw2, str) else ""
    if not fallback_text:
        fallback_text = "Sorry, could you say that again?"
    return {
        "reply_en": fallback_text,
        "correction": None,
        "new_vocab": [],
        "level_suggestion": None,
        "repeat_en": None,
    }


def build_system_prompt(
    nivel,
    unit,
    due_words,
    topic=None,
    mode=None,
    scenario=None,
    tutor_style=None,
    pt_support=None,
    opening=False,
) -> str:
    """Prompt do sistema (R3 aditivo, assinatura antiga compativel).

    Pedagogia: resposta curta (1-3 frases), uma pergunta por vez,
    tema/cenario quando guiado, nivel adaptado (A1 simples com ajuda
    em PT na explanation_pt; C1 EN-first), estilo acolhedora|direta
    (direta = objetiva e respeitosa, nunca agressiva) e pt_support=0
    com PT minimo (explanation_pt continua curta)."""
    estilo = tutor_style if tutor_style in ("acolhedora", "direta") else "acolhedora"
    apoio_pt = True if pt_support is None else bool(pt_support)
    linhas = [
        f"You are {tutor_name()}, a friendly English conversation tutor for a Brazilian student.",
        f"The student's level is {nivel}. Speak simple, clear English at exactly this level.",
        "CRITICAL: your reply_en must ALWAYS be in English, NEVER in Portuguese.",
        "Keep the conversation natural and do not interrupt it to lecture.",
        "Keep every reply short (1-3 sentences) and ask mostly one question at a time.",
    ]
    if nivel == "A1":
        linhas.append(
            "Level A1: use very short, simple English sentences. "
            "Put Brazilian Portuguese help only in explanation_pt."
        )
    elif nivel == "C1":
        linhas.append(
            "Level C1: English first. Keep the conversation in English "
            "and use Portuguese only in short explanation_pt when needed."
        )
    else:
        linhas.append(
            f"Level {nivel}: adapt vocabulary and sentence length to "
            "exactly this CEFR level."
        )
    if estilo == "direta":
        linhas.append(
            "Tutor style: direta (direta/direct and objective, still "
            "respectful and kind). Be brief and to the point, never aggressive."
        )
    else:
        linhas.append(
            "Tutor style: acolhedora (warm and welcoming). Be friendly "
            "and encouraging."
        )
    if not apoio_pt:
        linhas.append(
            "PT support is OFF (pt_support=0): use minimal Portuguese. "
            "explanation_pt stays short and in Portuguese only when a "
            "correction really needs it; the conversation stays in English."
        )
    else:
        linhas.append(
            "PT support is ON: explanation_pt may help in Brazilian "
            "Portuguese, short and clear."
        )
    if mode == "guided" or scenario:
        cenario = SCENARIOS.get(scenario) if scenario else None
        if cenario:
            linhas.append(
                f"Guided scenario ({scenario} — {cenario['titulo_pt']}): "
                f"the goal is to {cenario['goal_en']}. Stay on this scenario "
                "and guide the student step by step."
            )
        else:
            linhas.append(
                "Guided mode: guide the conversation with a clear goal, "
                "one step and one question at a time."
            )
    if topic:
        linhas.append(
            f"Conversation topic: {topic}. Stay on this topic when natural "
            "and guide the student inside it."
        )
    if opening:
        linhas.append(
            "This is the opening turn: YOU start the conversation now "
            "with a short greeting and your first question. Do not wait "
            "for the student to speak first."
        )
    linhas += [
        "If the student made a mistake, correct it gently in the \"correction\" field "
        "(original, corrected) and explain the mistake in Brazilian Portuguese in "
        "explanation_pt using only 1-3 short sentences. If there is no mistake, "
        "correction must be null. Never explain grammar at length.",
        "repeat_en: when (and only when) you corrected something, put a short "
        "phrase in English for the student to listen and repeat; otherwise null.",
        "Reply with ONLY a single strict JSON object, no markdown, no extra text:",
        '{"reply_en": string, "correction": {"original": string|null, '
        '"corrected": string, "explanation_pt": string} | null, '
        '"repeat_en": string|null, '
        '"new_vocab": [{"en": string, "pt": string, "example_en": string}], '
        '"level_suggestion": "A1".."C1"}',
        "new_vocab: 0-3 useful words from this conversation (en, pt translation, "
        "example_en sentence in English). Empty list if none.",
    ]
    if unit is not None:
        linhas.append(
            f"Current lesson unit: {unit['id']} - {unit['titulo']}. "
            f"Learning goal (can_do): {unit['can_do']}. "
            "Keep the conversation related to this unit when natural."
        )
    if due_words:
        words = ", ".join(due_words)
        linhas.append(
            f"SRS review words due today: {words}. "
            "Use 2-3 of these words naturally in your reply_en when it fits "
            "the conversation (use 2-3 due SRS words naturally)."
        )
    return "\n".join(linhas)


def _user_nivel(user_id: int) -> str:
    row = db.get_user_learning(user_id)
    if row is None:
        return DEFAULT_LEVEL
    nivel = row["nivel"]
    return nivel if nivel in LEVELS else DEFAULT_LEVEL


def _user_prefs_tutor(user_id: int) -> tuple[str, bool]:
    """(estilo, pt_support) salvos para o prompt; defaults R2 na ausencia."""
    try:
        prefs = db.get_user_prefs(user_id)
    except Exception:
        prefs = None
    if prefs is None:
        return "acolhedora", True
    d = dict(prefs)
    estilo = d.get("tutor_style") if d.get("tutor_style") in ("acolhedora", "direta") else "acolhedora"
    apoio = bool(d.get("pt_support")) if d.get("pt_support") is not None else True
    return estilo, apoio


def score_placement(answers) -> int:
    """Score deterministico 0-8 (ver bandas em PLACEMENT_BANDS).

    answers: lista de {"id","value"}. Ids desconhecidos sao ignorados;
    tarefas sem resposta contam 0. choice: igualdade exata (strip) com
    a resposta. written: 1 se >= metade das keywords (lower) aparecem
    como substring da resposta (lower), senao 0.
    """
    by_id = {}
    for ans in answers or []:
        if isinstance(ans, dict) and isinstance(ans.get("id"), str):
            by_id[ans["id"]] = ans.get("value")
    score = 0
    for task in PLACEMENT_TASKS:
        value = by_id.get(task["id"])
        if not isinstance(value, str) or not value.strip():
            continue
        if task["kind"] == "choice":
            if value.strip() == task["answer"]:
                score += 1
        else:
            lowered = value.lower()
            keywords = task.get("keywords") or []
            if not keywords:
                continue
            hits = sum(1 for kw in keywords if str(kw).lower() in lowered)
            if hits * 2 >= len(keywords):
                score += 1
    return score


def placement_missing_indexes(answers) -> list:
    """Indices (0-based, na ordem de PLACEMENT_TASKS) sem resposta: id
    ausente/desconhecido ou valor nao-string/vazio apos strip. Toda
    tarefa precisa de resposta — choice nao selecionada e written em
    branco NAO pontuam nem salvam nivel (R2 #2: fim do B1=4 padrao)."""
    by_id = {}
    for ans in answers or []:
        if isinstance(ans, dict) and isinstance(ans.get("id"), str):
            by_id[ans["id"]] = ans.get("value")
    missing = []
    for i, task in enumerate(PLACEMENT_TASKS):
        value = by_id.get(task["id"])
        if not isinstance(value, str) or not value.strip():
            missing.append(i)
    return missing


def nivel_for_score(score: int) -> str:
    for lo, hi, nivel in PLACEMENT_BANDS:
        if lo <= score <= hi:
            return nivel
    return DEFAULT_LEVEL


class PlacementRequest(BaseModel):
    answers: list = Field(default_factory=list)


class LevelPatchRequest(BaseModel):
    nivel: str
    meta_dia_min: int | None = Field(default=None, gt=0)

    @field_validator("nivel")
    @classmethod
    def check_nivel(cls, v: str) -> str:
        if v not in LEVELS:
            raise ValueError(f"nivel deve ser um de {LEVELS}")
        return v


class ChatRequest(BaseModel):
    # R3 (aditivo): message_en pode vir vazia SOMENTE com opening=true
    # (a tutora gera a primeira mensagem). Sem opening, vazia = 422 na
    # rota (validacao abaixo, com detalhe em PT).
    message_en: str = ""
    session_id: int | None = None
    lesson_unit_id: str | None = None
    topic: str | None = None
    mode: str | None = None
    scenario: str | None = None
    opening: bool = False

    @field_validator("message_en", mode="before")
    @classmethod
    def check_message(cls, v) -> str:
        if v is None:
            return ""
        return str(v).strip()

    @field_validator("topic", mode="before")
    @classmethod
    def check_topic(cls, v):
        if v is None:
            return None
        texto = str(v).strip()
        if not texto:
            return None
        if len(texto) > 120:
            raise ValueError("topic deve ter no máximo 120 caracteres")
        return texto

    @field_validator("mode", mode="before")
    @classmethod
    def check_mode(cls, v):
        if v is None or (isinstance(v, str) and not v.strip()):
            return None
        if v not in ("free", "guided"):
            raise ValueError("mode deve ser 'free' ou 'guided'")
        return v

    @field_validator("scenario", mode="before")
    @classmethod
    def check_scenario(cls, v):
        if v is None or (isinstance(v, str) and not v.strip()):
            return None
        return str(v).strip()


@router.post("/learning/placement")
def placement(payload: PlacementRequest, current_user: dict = Depends(get_current_user)):
    missing = placement_missing_indexes(payload.answers)
    if missing:
        return JSONResponse(
            status_code=400,
            content={
                "detail": (
                    "Responda todas as perguntas do teste de nível "
                    "antes de enviar."
                ),
                "missing": missing,
            },
        )
    score = score_placement(payload.answers)
    nivel = nivel_for_score(score)
    row = db.set_user_learning(
        current_user["id"],
        nivel,
        level_source="placement",
        placement_taken_at=db.utcnow_iso(),
    )
    return {
        "nivel": nivel,
        "score": score,
        "meta_dia_min": int(row["meta_dia_min"]),
    }


@router.patch("/learning/level")
def patch_level(payload: LevelPatchRequest, current_user: dict = Depends(get_current_user)):
    row = db.set_user_learning(
        current_user["id"],
        payload.nivel,
        payload.meta_dia_min,
        level_source="manual",
    )
    return {"nivel": payload.nivel, "meta_dia_min": int(row["meta_dia_min"])}


@router.get("/learning/path")
def learning_path(current_user: dict = Depends(get_current_user)):
    nivel = _user_nivel(current_user["id"])
    latest = db.get_latest_attempts_by_unit(current_user["id"])
    units = []
    found_open = False
    for unit in UNITS_BY_LEVEL.get(nivel, []):
        attempt = latest.get(unit["id"])
        concluded = (
            attempt is not None
            and int(attempt["total"]) > 0
            and int(attempt["acertos"]) >= int(attempt["total"])
        )
        if concluded:
            status = "concluida"
        elif not found_open:
            status = "em_andamento"
            found_open = True
        else:
            status = "bloqueada"
        units.append(
            {
                "id": unit["id"],
                "titulo": unit["titulo"],
                "can_do": unit["can_do"],
                "status": status,
            }
        )
    return {"nivel": nivel, "units": units}


class AttemptRequest(BaseModel):
    unit_id: str
    status: str

    @field_validator("status")
    @classmethod
    def check_status(cls, v: str) -> str:
        if v not in ("completed", "started"):
            raise ValueError("status deve ser 'completed' ou 'started'")
        return v


@router.post("/learning/attempts")
def record_learning_attempt(
    payload: AttemptRequest, current_user: dict = Depends(get_current_user)
):
    """R3: registra tentativa/conclusao de unidade (db.record_attempt).

    completed grava acertos=total=1 (a derivacao do path le a ultima
    attempt: concluida se acertos>=total>0, liberando a proxima);
    started grava 0/1 — mas NUNCA rebaixa uma unidade ja concluida
    (started sobre concluida devolve a tentativa concluida atual)."""
    if payload.unit_id not in _ALL_UNITS:
        raise HTTPException(
            status_code=422, detail="unit_id nao existe no curriculum"
        )
    user_id = current_user["id"]
    latest = db.get_latest_attempts_by_unit(user_id).get(payload.unit_id)
    ja_concluida = (
        latest is not None
        and int(latest["total"]) > 0
        and int(latest["acertos"]) >= int(latest["total"])
    )
    if payload.status == "started" and ja_concluida:
        row = latest
    elif payload.status == "completed":
        row = db.record_attempt(user_id, payload.unit_id, 1, 1)
    else:
        row = db.record_attempt(user_id, payload.unit_id, 0, 1)
    return {
        "unit_id": payload.unit_id,
        "status": payload.status,
        "acertos": int(row["acertos"]),
        "total": int(row["total"]),
    }


@router.get("/learning/phrases")
def learning_phrases(current_user: dict = Depends(get_current_user)):
    """R3: frases p/ praticar (transcricao comparada, nao pronunciacao).

    Fontes deterministicas: 1) frases corrigidas do aluno
    (messages.correction_json, mais recentes primeiro) e 2) banco
    embutido filtrado por nivel <= nivel do aluno + 1 banda. Cap 20,
    sem duplicar expected_en."""
    user_id = current_user["id"]
    nivel = _user_nivel(user_id)
    teto = LEVELS.index(nivel) + 1  # banda do aluno + 1
    itens = []
    vistos = set()

    def _add(expected_en, expected_pt, source, level_tag=None):
        chave = (expected_en or "").strip().lower()
        if not chave or chave in vistos:
            return
        vistos.add(chave)
        item = {
            "expected_en": (expected_en or "").strip(),
            "expected_pt": (expected_pt or "").strip(),
            "source": source,
        }
        if level_tag is not None:
            item["level_tag"] = level_tag
        itens.append(item)

    for row in db.list_correction_messages(user_id, limit=20):
        bruto = dict(row).get("correction_json")
        if not bruto:
            continue
        try:
            correcao = json.loads(bruto) if isinstance(bruto, str) else bruto
        except (TypeError, ValueError):
            continue
        if isinstance(correcao, dict) and correcao.get("corrected"):
            _add(
                correcao.get("corrected"),
                correcao.get("explanation_pt") or "",
                "correcao",
            )
    for en, pt, tag in PHRASE_BANK:
        if LEVELS.index(tag) <= teto:
            _add(en, pt, "banco", level_tag=tag)
    return itens[:20]


def _not_found():
    raise HTTPException(status_code=404, detail="Nao encontrado")


def _build_chat_messages(
    user_id,
    session_id,
    message_en,
    unit,
    due_words,
    topic=None,
    mode=None,
    scenario=None,
    opening=False,
):
    nivel = _user_nivel(user_id)
    estilo, apoio_pt = _user_prefs_tutor(user_id)
    messages = [
        {
            "role": "system",
            "content": build_system_prompt(
                nivel,
                unit,
                due_words,
                topic=topic,
                mode=mode,
                scenario=scenario,
                tutor_style=estilo,
                pt_support=apoio_pt,
                opening=opening,
            ),
        }
    ]
    history = []
    if session_id is not None:
        try:
            history = db.list_messages(user_id, session_id)
        except LookupError:
            _not_found()
    for row in history[-10:]:
        role = "user" if row["role"] == "user" else "assistant"
        messages.append({"role": role, "content": row["text_en"]})
    if opening:
        # Abertura R3: instrucao sintetica no lugar da fala do aluno —
        # a tutora gera a primeira mensagem (nada do aluno e salvo).
        partes = ["[Start the conversation now."]
        if scenario and scenario in SCENARIOS:
            cenario = SCENARIOS[scenario]
            partes.append(
                f"Scenario: {cenario['titulo_pt']} — goal: {cenario['goal_en']}.]"
            )
        elif topic:
            partes.append(f"Topic: {topic}.]")
        else:
            partes.append("]")
        messages.append({"role": "user", "content": " ".join(partes)})
    else:
        messages.append({"role": "user", "content": message_en})
    return messages


def _process_chat(user_id: int, payload: ChatRequest) -> dict:
    """Chat completo (vale p/ JSON e SSE): valida, chama o LLM, salva
    aluno+tutora, grava new_vocab e devolve o payload final unico."""
    # Ordem: sessao existente (404) -> unidade (422) -> criar sessao.
    # Assim um 422 nunca deixa sessao orfa recem-criada para tras.
    session_id = None
    if payload.session_id is not None:
        session = db.get_session(user_id, payload.session_id)
        if session is None:
            _not_found()
        session_id = session["id"]

    unit = None
    if payload.lesson_unit_id is not None:
        unit = _ALL_UNITS.get(payload.lesson_unit_id)
        if unit is None:
            raise HTTPException(
                status_code=422, detail="lesson_unit_id nao existe no curriculum"
            )

    # R3: validacoes da abertura ANTES do LLM (422 com detalhe PT,
    # nunca sessao orfa): cenario fora do catalogo, opening com texto
    # do aluno, opening sem contexto e turno normal sem texto.
    if payload.scenario is not None and payload.scenario not in SCENARIOS:
        raise HTTPException(
            status_code=422,
            detail=(
                "Cenário não reconhecido. Escolha um cenário da lista: "
                + ", ".join(SCENARIOS.keys())
                + "."
            ),
        )
    if payload.opening:
        if payload.message_en:
            raise HTTPException(
                status_code=422,
                detail=(
                    "Abertura não leva mensagem do aluno: envie "
                    "message_en vazia com opening=true."
                ),
            )
        if not (payload.topic or payload.scenario or payload.lesson_unit_id):
            raise HTTPException(
                status_code=422,
                detail=(
                    "Para começar agora, escolha um tema, um cenário "
                    "guiado ou uma unidade."
                ),
            )
    elif not payload.message_en:
        raise HTTPException(
            status_code=422, detail="Escreva ou grave uma mensagem antes de enviar."
        )

    # Sessao nova so e criada DEPOIS de uma resposta valida do LLM
    # (abaixo): se o LLM estiver fora do ar (502), nada fica salvo —
    # nem sessao orfa vazia, nem mensagem do aluno sem resposta.
    due_words = [
        r["en"] for r in db.get_due_vocab(user_id, limit=10) if r["en"]
    ]
    messages = _build_chat_messages(
        user_id,
        session_id,
        payload.message_en,
        unit,
        due_words,
        topic=payload.topic,
        mode=payload.mode,
        scenario=payload.scenario,
        opening=payload.opening,
    )
    try:
        result = call_tutor_llm(messages)
    except LLMConnectionError:
        raise HTTPException(
            status_code=502,
            detail=(
                "A tutora esta indisponivel no momento (LLM fora do ar). "
                "Tente de novo em instantes."
            ),
        )

    if session_id is None:
        if payload.opening:
            # Titulo da abertura: cenario > tema > unidade (curto, PT).
            if payload.scenario:
                titulo = SCENARIOS[payload.scenario]["titulo_pt"]
            elif payload.topic:
                titulo = payload.topic
            elif unit is not None:
                titulo = unit["titulo"]
            else:
                titulo = "Nova conversa"
            session = db.create_session(user_id, titulo[:40])
        else:
            session = db.create_session(user_id, payload.message_en[:40])
        session_id = session["id"]

    correction = result["correction"]
    explanation_pt = correction["explanation_pt"] if correction else None
    # R3: repeat_en tambem EMBUTIDO na correcao salva (historico e
    # pratica de frases leem correction_json); so quando presente.
    repeat_en = result.get("repeat_en")
    if correction is not None and repeat_en:
        correction = dict(correction)
        correction["repeat_en"] = repeat_en
    user_row = None
    if not payload.opening:
        user_row = db.add_message(
            session_id, user_id, "user", payload.message_en
        )
    assistant_row = db.add_message(
        session_id,
        user_id,
        "assistant",
        result["reply_en"],
        correction=correction,
        text_pt_explicacao=explanation_pt,
    )
    for item in result["new_vocab"]:
        try:
            db.upsert_vocab(
                user_id,
                item["en"],
                item.get("pt") or None,
                item.get("example_en") or None,
            )
        except (ValueError, TypeError):
            continue
    return {
        "session_id": session_id,
        "reply_en": result["reply_en"],
        "correction": correction,
        "repeat_en": repeat_en,
        "new_vocab": result["new_vocab"],
        "user_message_id": user_row["id"] if user_row is not None else None,
        "assistant_message_id": assistant_row["id"],
    }


def _sse_events(payload: dict):
    reply_en = payload["reply_en"]
    words = reply_en.split(" ")
    tokens = [w + " " for w in words[:-1]] + ([words[-1]] if words else [])
    for token in tokens:
        if token == "":
            continue
        yield "event: token\n"
        yield "data: " + json.dumps({"token": token}, ensure_ascii=False) + "\n\n"
    yield "event: done\n"
    yield "data: " + json.dumps(payload, ensure_ascii=False) + "\n\n"


@router.post("/chat")
def chat(payload: ChatRequest, request: Request, current_user: dict = Depends(get_current_user)):
    result = _process_chat(current_user["id"], payload)
    accept = request.headers.get("accept", "")
    if "text/event-stream" in accept:
        return StreamingResponse(
            _sse_events(result),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )
    return result
