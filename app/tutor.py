"""Tutor conversacional + plano CEFR (Todo 4, plano l.129-137).

Contratos (governados pelo plano):

(a) Persona: tutora de conversa em ingles simples no nivel do aluno.
    Nome configuravel via env TUTOR_NAME (default "Mia"). Corrige SEM
    interromper a conversa e explica o erro em PT-BR (1-3 frases, nunca
    aula longa de gramatica). R6: o idioma PRINCIPAL segue o modo
    persistido do aluno (conversation_mode, default 'aprender'):
    aprender = reply_pt principal em PT-BR e frase_en ensinando a dizer
    em ingles; praticar = reply_en principal com reply_pt de ajuda;
    imersao = reply_en principal, PT so na correcao. Pedido explicito
    de portugues no turno ("explique em português", "não entendi")
    forca reply_pt principal naquele turno, sem trocar o modo salvo.

(b) LLM client stdlib (urllib, sem dependencia nova): POST
    {LLM_BASE_URL:-http://llm:11434}/api/chat com
    {model: {TUTOR_MODEL:-gemma4:12b}, messages: [...], stream: false,
     think: false, options: {num_predict: 1024}} (latencia R1, medido)
    (shape Ollama; ver docs/model-decision.md). A `content` da resposta
    deve ser JSON estrito:
    {"reply_en": str|null, "reply_pt": str|null,
     "phrase_en": {"en": str, "pt": str}|null,
     "correction": {"original": str|null, "corrected": str,
                    "explanation_pt": str} | null,
     "repeat_en": str|null,
     "new_vocab": [{"en","pt","example_en"}],
     "level_suggestion": "A1..C1"}
    Campos novos (R6) sao aditivos e tolerantes: ausentes/invalidos
    viram null, nunca quebram o chat; basta UM dos dois replies.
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

import contextlib
import json
import os
import re
import sqlite3
import threading
import time
import unicodedata
import urllib.error
import urllib.request
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field, field_validator

from app import curriculum, db, errors, level, plan, scoring
from app.auth import get_current_user

router = APIRouter(prefix="/api", tags=["tutor"])

LEVELS = ("A1", "A2", "B1", "B2", "C1")
DEFAULT_LEVEL = "A1"  # default documentado sem placement (plano l.130)

# R6: modo de conversa persistido por aluno (user_prefs.conversation_mode,
# default aprender p/ todos). O prompt de CADA turno incorpora o modo.
CONVERSATION_MODES = ("aprender", "praticar", "imersao")
DEFAULT_CONVERSATION_MODE = "aprender"

# R6 OVERRIDE: pedido explicito de ajuda em portugues neste turno.
# Comparacao normalizada (sem acentos, minuscula) — ver pediu_portugues.
_PEDIDOS_PORTUGUES = (
    "em portugues",
    "em pt-br",
    "em pt br",
    "nao entendi",
    "nao sei dizer",
    "como se diz",
    "como fala",
    "como falo",
    "como dizer",
    "me ajuda",
    "me ajude",
    "me explica",
    "explique em portugues",
    "explica em portugues",
    "explica pra mim",
    "explique pra mim",
    "explica em pt",
    "traduz",
    "traducao",
    "portugues, por favor",
    "por favor em portugues",
)


def _normalizar_texto(texto) -> str:
    """minuscula + sem acentos (NFD sem marcas) p/ comparar pedidos PT."""
    bruto = unicodedata.normalize("NFD", str(texto or "").lower())
    return "".join(c for c in bruto if unicodedata.category(c) != "Mn")


def pediu_portugues(texto) -> bool:
    """True se o aluno pediu ajuda/explicacao em portugues neste turno.

    Cobre as variantes do spec normalizadas: "em português",
    "não entendi", "me ajuda", "explique em português" e similares.
    So muda o prompt DESTE turno (reply_pt principal); o modo salvo
    nao muda."""
    if not texto or not str(texto).strip():
        return False
    normalizado = _normalizar_texto(texto)
    return any(pedido in normalizado for pedido in _PEDIDOS_PORTUGUES)


def modo_conversa_valido(valor) -> str:
    """Modo valido ou o default aprender (leitura tolerante de prefs)."""
    return valor if valor in CONVERSATION_MODES else DEFAULT_CONVERSATION_MODE


LLM_TIMEOUT_SECONDS = 60

# ---------------------------------------------------------------------------
# Teto real (em Python) do `new_vocab` que o LLM pode sugerir. O prompt
# JA pede "0-3 useful words"; o teto aqui e o que VALE (o LLM nao decide
# quantas palavras entram no SRS).
SRS_LLM_NEW_VOCAB_CAP = 3

# Tetos de CONTEXTO do prompt (a co-residencia de GPU nao sobra: o
# `OLLAMA_CONTEXT_LENGTH` e 8192 e o gemma4:12b + whisper ocupam quase
# toda a VRAM). O material curado da unidade entra LIMITADO e ORDENADO
# por relevancia ao passo ativo.
PROMPT_MAX_VOCAB = 8
PROMPT_MAX_FRASES = 3
PROMPT_MAX_TOPICOS = 2

# Fallback AMIGAVEL: quando o LLM devolve lixo (JSON invalido) na 2a
# tentativa, o aluno recebe um texto que convida a repetir — NUNCA o
# JSON cru do modelo. O turno nao se perde: 200, `correction` None e
# `new_vocab` vazio.
FALLBACK_AMIGAVEL = (
    "Sorry, I did not catch that. Could you say it again in English?"
)

# O OBJETIVO do aluno traduzido pt-BR -> EN curto (o prompt e em EN).
# A chave e a MESMA de `app/plan.py:GOAL_TASK_AFFINITY`; a entrada
# "sem_afinidade" e a usada quando o `goal` e nulo/vazio/invalido.
GOAL_PROMPT_EN = {
    plan.GOAL_SEM_AFINIDADE: (
        "the learner has no stated goal yet, so practise the task of the "
        "current unit in a generic, everyday way"
    ),
    "viagem": (
        "the learner wants practical travel English: useful phrases for "
        "transport, accommodation, restaurants and asking for directions"
    ),
    "trabalho": (
        "the learner wants professional English for work: introductions, "
        "explaining their routine, meetings and polite requests"
    ),
    "estudos": (
        "the learner wants English for studying: explaining what they "
        "learned, giving an argument and using academic connectors"
    ),
    "morar-fora": (
        "the learner wants everyday survival English for living abroad: "
        "handling daily errands, appointments and paperwork"
    ),
    "hobby": (
        "the learner wants free conversation about their interests and "
        "hobbies"
    ),
    "outro": (
        "the learner has a personal goal of their own; keep the "
        "conversation open and practical"
    ),
}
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


def _explicacao_fallback(family) -> str:
    """Explicacao PT-BR curta quando o LLM mandou `correction` sem
    `explanation_pt` (o payload NUNCA e derrubado por isso).

    O texto e derivado da FAMILIA ativa (taxonomia de `app/errors.py`),
    nao do LLM: e uma constatacao do servidor, nao uma avaliacao.
    """
    if family and family in errors.ERROR_FAMILIES:
        return (
            "Revise esta parte da frase: o ponto principal a corrigir "
            f"agora e o uso de {family.replace('_', ' ')}."
        )
    return (
        "Revise esta parte da frase: ajuste o uso das palavras e a "
        "ordem para deixar a frase mais natural em ingles."
    )


def _correction_tolerante(correction, family=None):
    """Normaliza a `correction` do LLM SEM nunca derrubar o payload.

    Devolve a correcao normalizada ou `None` (descartada). A regra
    NORMATIVA: so a AUSENCIA de `reply_en`/`reply_pt` derruba o payload
    inteiro; uma correcao incompleta e DESCARTADA (ou completada com
    uma explicacao de fallback) e o `reply` do aluno e preservado.

    - `correction` ausente/None -> None (turno salvo sem correcao);
    - `correction` NAO e objeto (string/number/lista) -> None
      (descartada, reply preservada);
    - `corrected` ausente/vazio -> None (descartada, reply preservada);
    - `explanation_pt` ausente/vazio -> a correcao e MANTIDA e a
      explicacao e preenchida pelo fallback da familia ativa;
    - `original`/`family`/`rung_achieved` sao tolerantes: `original`
      vira str, `family` so vale se for da taxonomia, `rung_achieved`
      so vale se for inteiro dentro de `0..LADDER_MAX_RUNG`.
    """
    if correction is None:
        return None
    if not isinstance(correction, dict):
        return None
    corrected = correction.get("corrected")
    if not isinstance(corrected, str) or not corrected.strip():
        return None
    explanation_pt = correction.get("explanation_pt")
    if not isinstance(explanation_pt, str) or not explanation_pt.strip():
        explanation_pt = _explicacao_fallback(family)
    original = correction.get("original")
    if original is not None and not isinstance(original, str):
        original = str(original)
    saida = {
        "original": original,
        "corrected": corrected.strip(),
        "explanation_pt": explanation_pt.strip(),
    }
    # `family`/`rung_achieved` sao SUGESTOES do LLM (regra 11: quem
    # decide o degrau gravado e o servidor). O schema novo expoe os
    # dois; aqui eles so valem se forem coerentes com a taxonomia.
    familia = correction.get("family")
    if isinstance(familia, str) and familia.strip():
        familia = familia.strip()
        if familia in errors.ERROR_FAMILIES:
            saida["family"] = familia
    rung = correction.get("rung_achieved")
    if (
        isinstance(rung, int)
        and not isinstance(rung, bool)
        and 0 <= rung <= errors.LADDER_MAX_RUNG
    ):
        saida["rung_achieved"] = rung
    return saida


def parse_tutor_payload(raw: str, family=None):
    """Valida a saida do LLM no schema do plano; None se invalida.

    REGRA NORMATIVA (todo 10): o payload SO e rejeitado quando falta
    o `reply` (nem `reply_en` nem `reply_pt` com texto). Uma
    `correction` incompleta NUNCA invalida a resposta do aluno — ela e
    descartada (ou completada com a explicacao de fallback da familia
    ativa) e o `reply` e preservado.

    Regras R6 (aditivas/tolerantes): reply_en e reply_pt sao str|null —
    basta UM deles nao-vazio (aprender vive so de reply_pt); phrase_en
    ausente/invalida vira None sem invalidar o resto. new_vocab lista —
    itens invalidos sao descartados e o total e limitado a
    `SRS_LLM_NEW_VOCAB_CAP` (o teto real e em Python, nao no prompt);
    level_suggestion ausente vira None (e IGNORADO: nao muda o nivel —
    `level_suggestion_applied` fica False). Saida pre-R6 (so reply_en)
    continua valida.
    """
    obj = _extract_json_object(raw)
    if obj is None:
        return None
    reply_en = obj.get("reply_en")
    reply_en = reply_en.strip() if isinstance(reply_en, str) and reply_en.strip() else None
    reply_pt = obj.get("reply_pt")
    reply_pt = reply_pt.strip() if isinstance(reply_pt, str) and reply_pt.strip() else None
    if reply_en is None and reply_pt is None:
        return None
    # R6: frase ensinada {en, pt}; qualquer desvio vira None tolerante.
    phrase_en = None
    frase_bruta = obj.get("phrase_en")
    if isinstance(frase_bruta, dict):
        fen = frase_bruta.get("en")
        fpt = frase_bruta.get("pt")
        if (
            isinstance(fen, str) and fen.strip()
            and isinstance(fpt, str) and fpt.strip()
        ):
            phrase_en = {"en": fen.strip(), "pt": fpt.strip()}
    # TOLERANTE: a correcao nunca derruba o payload (so a falta de
    # `reply` derruba).
    correction = _correction_tolerante(obj.get("correction"), family=family)
    new_vocab = []
    raw_vocab = obj.get("new_vocab")
    if isinstance(raw_vocab, list):
        for item in raw_vocab:
            if len(new_vocab) >= SRS_LLM_NEW_VOCAB_CAP:
                break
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
        "reply_en": reply_en,
        "reply_pt": reply_pt,
        "phrase_en": phrase_en,
        "correction": correction,
        "new_vocab": new_vocab,
        "level_suggestion": level_suggestion,
        # O LLM nunca muda o nivel do aluno: a sugestao e lida, mas
        # NUNCA aplicada (o campo explicito deixa o descarte visivel).
        "level_suggestion_applied": False,
        "repeat_en": repeat_en,
    }


def call_tutor_llm(messages, family=None):
    """LLM com 1 retry em JSON invalido. Devolve payload validado.

    - JSON valido (1a ou 2a chamada): payload do schema.
    - Invalido nas 2: FALLBACK AMIGAVEL — reply_en = `FALLBACK_AMIGAVEL`
      (texto AMIGAVEL, NUNCA o JSON cru do modelo), correction null,
      new_vocab []. Nunca excecao por invalido.
    - LLMConnectionError propaga (rota -> 502).

    `family` e a familia de erro ATIVA da sessao (taxonomia de
    `app/errors.py`): ela completa a `explanation_pt` ausente e vem no
    schema do retry.
    """
    raw = _call_llm_once(messages)
    parsed = parse_tutor_payload(raw, family=family)
    if parsed is not None:
        return parsed
    retry_messages = messages + [
        {"role": "assistant", "content": raw},
        {
            "role": "system",
            "content": (
                "Your last reply was not valid JSON. Reply again with "
                "ONLY a single valid JSON object in exactly this shape: "
                '{"reply_en": string|null, "reply_pt": string|null,'
                ' "phrase_en": {"en": string, "pt": string} or null,'
                ' "correction": {"original": string|null,'
                ' "corrected": string, "explanation_pt": string,'
                ' "family": string|null, "rung_achieved": integer|null} or null,'
                ' "repeat_en": string|null,'
                ' "new_vocab": [{"en": string, "pt": string,'
                ' "example_en": string}], "level_suggestion": "A1"}'
                ' At least one of reply_en/reply_pt must be a non-empty string.'
            ),
        },
    ]
    raw2 = _call_llm_once(retry_messages)
    parsed2 = parse_tutor_payload(raw2, family=family)
    if parsed2 is not None:
        return parsed2
    return {
        "reply_en": FALLBACK_AMIGAVEL,
        "reply_pt": None,
        "phrase_en": None,
        "correction": None,
        "new_vocab": [],
        "level_suggestion": None,
        "level_suggestion_applied": False,
        "repeat_en": None,
    }


def _goal_do_aluno(user_id: int) -> str:
    """Objetivo do aluno (`user_prefs.goal`) no vocabulario de
    `app/plan.py:GOAL_TASK_AFFINITY`.

    Goal NULO, vazio ou invalido cai em `plan.GOAL_SEM_AFINIDADE`
    ("sem_afinidade") — a entrada padrao do mapa: o onboarding pulado
    nao pode quebrar o prompt.
    """
    try:
        prefs = db.get_user_prefs(user_id)
    except Exception:
        prefs = None
    bruto = dict(prefs).get("goal") if prefs is not None else None
    if bruto is None:
        return plan.GOAL_SEM_AFINIDADE
    texto = str(bruto).strip().casefold()
    if not texto or texto not in plan.GOAL_TASK_AFFINITY:
        return plan.GOAL_SEM_AFINIDADE
    return texto


def _meta_dia_min(user_id: int) -> int:
    """Meta diaria do aluno (`user_learning.meta_dia_min`), em minutos.

    Linha ausente / valor invalido -> `db.META_DIA_MIN_DEFAULT` (15).
    """
    try:
        row = db.get_user_learning(user_id)
    except Exception:
        row = None
    if row is None:
        return db.META_DIA_MIN_DEFAULT
    try:
        valor = int(dict(row).get("meta_dia_min"))
    except (TypeError, ValueError):
        return db.META_DIA_MIN_DEFAULT
    return valor if valor > 0 else db.META_DIA_MIN_DEFAULT


def _step_ativo_da_sessao(user_id: int, session_id) -> str | None:
    """`step_id` ativo da sessao do dia (`learning_sessions.step_id`).

    Leitura tolerante: coluna ausente (banco pre-v10) ou sessao sem
    passo -> `None` (o prompt usa a ordem curada do curriculo).
    """
    if session_id is None:
        return None
    try:
        with db.get_connection() as conn:
            row = conn.execute(
                "SELECT step_id FROM learning_sessions"
                " WHERE id = ? AND user_id = ?",
                (int(session_id), int(user_id)),
            ).fetchone()
    except Exception:
        return None
    if row is None:
        return None
    valor = row["step_id"] if not isinstance(row, tuple) else row[0]
    return valor if isinstance(valor, str) and valor.strip() else None


def _tokens_do_passo(unit_id: str, step_id) -> list[str]:
    """Palavras de EN que o PASSO ATIVO destaca (relevancia p/ ordenar
    o vocabulario do prompt).

    O passo vem do curriculo (`app/curriculum.py:unit_steps`): o `s1`
    destaca a palavra da traducao, o `s2` as palavras-chave e o `s3` a
    palavra esperada. O `s4` (producao livre) nao destaca palavra
    nenhuma -> lista vazia (a ordem curada vale).
    """
    if not unit_id or not step_id:
        return []
    try:
        passos = curriculum.unit_steps(unit_id)
    except Exception:
        return []
    tokens: list[str] = []
    for passo in passos:
        if passo.get("step_id") != step_id:
            continue
        for item in passo.get("items") or []:
            if not isinstance(item, dict):
                continue
            alvos = []
            prompt_en = item.get("prompt_en")
            if isinstance(prompt_en, str) and prompt_en.strip():
                alvos.append(prompt_en)
            keywords = item.get("keywords")
            if isinstance(keywords, list):
                alvos.extend(k for k in keywords if isinstance(k, str))
            expected = item.get("expected_word")
            if isinstance(expected, str) and expected.strip():
                alvos.append(expected)
            for alvo in alvos:
                for bruto in str(alvo).split():
                    token = bruto.strip(".,!?\"'()").casefold()
                    if token and token not in tokens:
                        tokens.append(token)
    return tokens


def _conteudo_da_unidade(unit, step_id=None) -> dict:
    """Conteudo curado da unidade (fonte unica: `app.curriculum.py`).

    Devolve `vocabulario` (pares en/pt ORDENADOS por relevancia ao
    passo ativo), `frases_modelo` e `topicos_conversa`. Se o loader
    falhar, cai no proprio dict da unidade (que vem do mesmo JSON).
    """
    unit_id = unit.get("id") if isinstance(unit, dict) else None
    conteudo = None
    if unit_id:
        try:
            conteudo = curriculum.content_for_prompt(unit_id)
        except Exception:
            conteudo = None
    if not conteudo:
        conteudo = {
            "unit_id": unit_id,
            "titulo": unit.get("titulo") if isinstance(unit, dict) else "",
            "can_do": unit.get("can_do") if isinstance(unit, dict) else "",
            "vocabulario": list((unit or {}).get("vocabulario") or []),
            "frases_modelo": list((unit or {}).get("frases_modelo") or []),
            "topicos_conversa": list((unit or {}).get("topicos_conversa") or []),
        }
    vocab = []
    for item in conteudo.get("vocabulario") or []:
        if not isinstance(item, dict):
            continue
        en = item.get("en")
        pt = item.get("pt")
        if not isinstance(en, str) or not en.strip():
            continue
        vocab.append({"en": en.strip(), "pt": pt if isinstance(pt, str) else ""})
    tokens = _tokens_do_passo(unit_id, step_id)
    if tokens:
        def _relevante(item):
            partes = [
                t.strip(".,!?\"'()").casefold()
                for t in str(item["en"]).split()
                if t.strip(".,!?\"'()")
            ]
            return any(p in tokens for p in partes)

        vocab = sorted(vocab, key=lambda item: 0 if _relevante(item) else 1)
    return {
        "unit_id": conteudo.get("unit_id"),
        "titulo": conteudo.get("titulo"),
        "can_do": conteudo.get("can_do"),
        "vocabulario": vocab,
        "frases_modelo": [f for f in (conteudo.get("frases_modelo") or []) if f],
        "topicos_conversa": [t for t in (conteudo.get("topicos_conversa") or []) if t],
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
    conversation_mode=None,
    force_pt=False,
    goal=None,
    meta_dia_min=None,
    family=None,
    step_id=None,
) -> str:
    """Prompt do sistema (R3 aditivo; R6 ganha modo de conversa).

    Pedagogia: resposta curta (1-3 frases), uma pergunta por vez,
    tema/cenario quando guiado, nivel adaptado, estilo acolhedora|
    direta (direta = objetiva e respeitosa, nunca agressiva),
    pt_support (1 = muito apoio em PT, 0 = pouco, exceto que aprender
    e pedido explicito de PT sao sempre liderados em portugues) e o
    conversation_mode DESTE turno: aprender (reply_pt principal +
    phrase_en ensinando ingles), praticar (reply_en principal, PT de
    ajuda) ou imersao (reply_en, PT so na correcao). force_pt e o
    OVERRIDE R6: o aluno pediu portugues neste turno — reply_pt
    principal obrigatorio, sem mudar o modo salvo.

    Todo 10 (aditivo): o OBJETIVO do aluno (`goal`) escolhe o
    tom/enfase da tarefa, a META diaria (`meta_dia_min`) entra como
    orcamento de tempo, o CONTEUDO CURADO da unidade (vocabulario,
    frases-modelo, topicos — via `app.curriculum.content_for_prompt`,
    limitado e ordenado por relevancia ao passo ativo) entra no prompt,
    e a FAMILIA-ALVO de erro ativa (uma por sessao, taxonomia de
    `app/errors.py`) instrui o modelo a focar UMA familia — nunca uma
    lista. O LLM NUNCA da nota: a avaliacao deterministica e do
    servidor (`app/scoring.py`).
    """
    estilo = tutor_style if tutor_style in ("acolhedora", "direta") else "acolhedora"
    apoio_pt = True if pt_support is None else bool(pt_support)
    modo_conv = modo_conversa_valido(conversation_mode)
    goal_key = goal if goal in plan.GOAL_TASK_AFFINITY else plan.GOAL_SEM_AFINIDADE
    try:
        meta_min = int(meta_dia_min)
    except (TypeError, ValueError):
        meta_min = db.META_DIA_MIN_DEFAULT
    if meta_min <= 0:
        meta_min = db.META_DIA_MIN_DEFAULT
    linhas = [
        f"You are {tutor_name()}, a friendly English conversation tutor for a Brazilian student.",
        f"The student's level is {nivel}. Speak simple, clear language at exactly this level.",
        "Keep the conversation natural and do not interrupt it to lecture.",
        "Keep every reply short (1-3 sentences) and ask mostly one question at a time.",
    ]
    if nivel == "A1":
        linhas.append(
            "Level A1: use very short, simple sentences. In aprender "
            "mode keep the Portuguese simple too; in English modes keep "
            "English phrases very short."
        )
    elif nivel == "C1":
        linhas.append(
            "Level C1: English first in praticar/imersao modes; in "
            "aprender mode the Portuguese reply can be natural and "
            "precise, with English phrases at C1 level."
        )
    else:
        linhas.append(
            f"Level {nivel}: adapt vocabulary and sentence length to "
            "exactly this CEFR level."
        )
    # Todo 10: o OBJETIVO do aluno escolhe o TOM/ÊNFASE da tarefa. O
    # `goal` NULO/vazio/invalido cai em "sem afinidade" (a entrada
    # padrao de `plan.GOAL_TASK_AFFINITY`) — o onboarding pulado nunca
    # quebra o prompt.
    linhas.append(
        f"LEARNER GOAL ({goal_key}): {GOAL_PROMPT_EN.get(goal_key, GOAL_PROMPT_EN[plan.GOAL_SEM_AFINIDADE])}. "
        "Shape the topic and the useful phrases around this goal."
    )
    linhas.append(
        f"DAILY TIME BUDGET: keep this session within about {meta_min} minutes "
        "of study time (the learner's daily target). Keep the exchange "
        "short enough to fit that budget."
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
            "PT support is OFF (pt_support=0): pouco apoio — use little "
            "Portuguese scaffolding: short help only when needed and "
            "explanation_pt short. EXCEPTION: aprender mode and explicit "
            "Portuguese requests are ALWAYS led in Portuguese (reply_pt "
            "main), even with pt_support=0."
        )
    else:
        linhas.append(
            "PT support is ON (pt_support=1): muito apoio — generous "
            "Brazilian Portuguese scaffolding: explain, translate and "
            "give examples in Portuguese when it helps the student."
        )
    # R6: instrucoes do modo DESTE turno (sempre, nao so na abertura).
    if modo_conv == "aprender":
        linhas += [
            "CONVERSATION MODE: aprender (Aprender com ajuda em português) — the DEFAULT mode.",
            "MAIN REPLY LANGUAGE: reply_pt. Your main reply must be reply_pt: a full, natural Brazilian Portuguese conversational reply, short and warm, ending with ONE question or ONE small exercise.",
            "Teaching: when the student wants to say something (they wrote in Portuguese) or a useful chunk fits, teach how to say it in English: phrase_en = {\"en\": a natural English sentence, \"pt\": its Portuguese meaning}; present the phrase inside reply_pt and invite the student to repeat it aloud (repita comigo / tente repetir).",
            "reply_en in this mode may be a short English practice line or null — the student does NOT depend on reply_en here. If the student wrote in English with a mistake, still correct it (correction field) and CONTINUE the conversation in Portuguese (reply_pt).",
            "If the student writes in Portuguese, answer in Portuguese and teach the English phrase. Never demand English-only.",
        ]
    elif modo_conv == "praticar":
        linhas += [
            "CONVERSATION MODE: praticar (Praticar inglês com ajuda).",
            "MAIN REPLY LANGUAGE: reply_en. Your main reply is reply_en: short English at the student's level, mostly one question at a time.",
            "reply_pt in this mode is help only: a translation or short explanation when the student struggles, writes in Portuguese or makes a mistake; otherwise null or very short.",
            "phrase_en is optional when teaching a useful English chunk. Corrections keep explanation_pt in Portuguese.",
        ]
    else:  # imersao
        linhas += [
            "CONVERSATION MODE: imersao (Imersão em inglês).",
            "MAIN REPLY LANGUAGE: reply_en. Your main reply is reply_en in English at the student's level.",
            "Portuguese ONLY in explanation_pt when correcting a mistake, or when the student explicitly asks for help in Portuguese. Otherwise reply_pt must be null.",
            "phrase_en is optional when teaching a useful English chunk.",
        ]
    if force_pt:
        linhas += [
            "OVERRIDE: the student explicitly asked for Portuguese this turn (\"explique em português\" / \"não entendi\" / help in Portuguese). Ignore the mode's main language FOR THIS TURN ONLY.",
            "OVERRIDE RULE: reply_pt is REQUIRED and is the main reply this turn, in natural Brazilian Portuguese, explaining fully in Portuguese. reply_en may be null or a short practice line. Do not change the saved mode: next turn returns to the mode above unless the student asks for Portuguese again.",
        ]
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
        if modo_conv == "aprender" and not force_pt:
            linhas.append(
                "Opening in aprender mode: greet warmly in Portuguese in "
                "reply_pt and invite the student to say what they want to "
                "learn (\"O que você quer aprender ou dizer em inglês?\"). "
                "Do NOT open with an English-only demand."
            )
        elif modo_conv == "praticar":
            linhas.append(
                "Opening in praticar mode: greet in English in reply_en "
                "(short, level-fit) and offer Portuguese help if needed."
            )
        elif modo_conv == "imersao" and not force_pt:
            linhas.append(
                "Opening in imersao mode: greet in English in reply_en "
                "and ask your first question in English."
            )
    # Todo 10: a FAMILIA-ALVO ativa (uma por sessao) entra como foco
    # UNICO — o modelo corrige UMA familia de erro por vez, nunca uma
    # lista. Sem familia ativa, o modelo corrige o que notar, mas sem
    # inventar uma lista de erros.
    if family and family in errors.ERROR_FAMILIES:
        linhas += [
            f"TARGET ERROR FAMILY ({family}): this session's active family is "
            f"'{family}'. Focus the correction on THIS family only — one "
            "family per session, never a list of different mistakes. If the "
            "student made no mistake of this family, say nothing about it "
            "and keep the conversation going.",
            f"correction.family: when you correct something of this family, set "
            f"\"family\": \"{family}\". correction.rung_achieved: set the integer "
            "0..3 for how far the learner got with your help (0 = did not get "
            "it, 3 = got it on their own). These are SUGGESTIONS: the server "
            "decides the level that is actually recorded.",
        ]
    else:
        linhas.append(
            "Correct at most ONE thing per turn: if the student made a "
            "mistake, point to that single mistake; never list several "
            "corrections at once."
        )
    linhas += [
        "If the student made a mistake, correct it gently in the \"correction\" field "
        "(original, corrected) and explain the mistake in Brazilian Portuguese in "
        "explanation_pt using only 1-3 short sentences. explanation_pt is ALWAYS "
        "in Brazilian Portuguese, in every mode. If there is no mistake, "
        "correction must be null. Never explain grammar at length.",
        "repeat_en: when (and only when) you corrected something, put a short "
        "phrase in English for the student to listen and repeat; otherwise null.",
        "phrase_en: {\"en\": natural English sentence, \"pt\": Portuguese meaning} "
        "when teaching how to say something; otherwise null.",
        "reply_en/reply_pt follow the MAIN REPLY LANGUAGE of the mode above "
        "(or the OVERRIDE rule). At least one of them must be a non-empty string.",
        "You are a TEACHER, not a grader: never give a score, a grade, a "
        "percentage or a level judgement of the learner. Never write "
        "\"nota\", \"score\", \"grade\" or \"nivel\" anywhere in your reply.",
        "Reply with ONLY a single strict JSON object, no markdown, no extra text:",
        '{"reply_en": string|null, "reply_pt": string|null, '
        '"phrase_en": {"en": string, "pt": string}|null, '
        '"correction": {"original": string|null, '
        '"corrected": string, "explanation_pt": string, '
        '"family": string|null, "rung_achieved": integer|null} | null, '
        '"repeat_en": string|null, '
        '"new_vocab": [{"en": string, "pt": string, "example_en": string}], '
        '"level_suggestion": "A1".."C1"}',
        "new_vocab: 0-3 useful words from this conversation (en, pt translation, "
        "example_en sentence in English). Empty list if none.",
    ]
    if unit is not None:
        # Todo 10: o CONTEUDO CURADO da unidade (vocabulario en/pt,
        # frases-modelo, topicos) entra no prompt — a fonte e
        # `app.curriculum.content_for_prompt` (fonte unica). O tamanho
        # e LIMITADO (VRAM/contexto) e ordenado por relevancia ao passo
        # ativo.
        conteudo = _conteudo_da_unidade(unit, step_id=step_id)
        linhas.append(
            f"Current lesson unit: {conteudo['unit_id']} - {conteudo['titulo']}. "
            f"Learning goal (can_do): {conteudo['can_do']}. "
            "Keep the conversation related to this unit when natural."
        )
        vocab = conteudo["vocabulario"][:PROMPT_MAX_VOCAB]
        if vocab:
            pares = ", ".join(f"{w['en']} = {w['pt']}" for w in vocab)
            linhas.append(
                f"Unit vocabulary (use a few of these, naturally): {pares}."
            )
        frases = conteudo["frases_modelo"][:PROMPT_MAX_FRASES]
        if frases:
            linhas.append(
                "Model sentences from this unit (you may reuse one as support): "
                + "; ".join(frases)
                + "."
            )
        topicos = conteudo["topicos_conversa"][:PROMPT_MAX_TOPICOS]
        if topicos:
            linhas.append(
                "Conversation topics from this unit: " + "; ".join(topicos) + "."
            )
    if due_words:
        words = ", ".join(due_words)
        linhas.append(
            f"SRS review words due today: {words}. "
            "Use 2-3 of these words naturally in your main reply when it "
            "fits the conversation (use 2-3 due SRS words naturally)."
        )
    return "\n".join(linhas)


def _familia_da_sessao(user_id: int, session_id) -> str | None:
    """Familia de erro ATIVA na sessao (`app/errors.py:session_family`).

    `None` quando nao ha sessao, quando o banco ainda nao tem a tabela
    `ladder_state` (banco pre-v10) ou quando a sessao nao tem familia
    ativa. Leitura tolerante: NUNCA derruba o chat.
    """
    if session_id is None:
        return None
    try:
        familia = errors.session_family(int(user_id), int(session_id))
    except Exception:
        return None
    return familia if familia in errors.ERROR_FAMILIES else None


def _user_nivel(user_id: int) -> str:
    row = db.get_user_learning(user_id)
    if row is None:
        return DEFAULT_LEVEL
    nivel = row["nivel"]
    return nivel if nivel in LEVELS else DEFAULT_LEVEL


def _user_prefs_tutor(user_id: int) -> tuple[str, bool, str]:
    """(estilo, pt_support, conversation_mode) salvos p/ o prompt.

    Defaults R2/R6 na ausencia: acolhedora, pt_support=True e
    conversation_mode='aprender' (o padrao R6 p/ todo aluno)."""
    try:
        prefs = db.get_user_prefs(user_id)
    except Exception:
        prefs = None
    if prefs is None:
        return "acolhedora", True, DEFAULT_CONVERSATION_MODE
    d = dict(prefs)
    estilo = d.get("tutor_style") if d.get("tutor_style") in ("acolhedora", "direta") else "acolhedora"
    apoio = bool(d.get("pt_support")) if d.get("pt_support") is not None else True
    return estilo, apoio, modo_conversa_valido(d.get("conversation_mode"))


def _texto_historico_tutora(row) -> str:
    """Texto da tutora no historico p/ o LLM: o reply PRINCIPAL guardado.

    R6: turnos aprender/override guardam reply_pt+main_lang embutidos
    (correction_json quando ha correcao; metadados JSON em
    text_pt_explicacao quando nao ha). Sem metadados (turno legado),
    vale text_en como antes."""
    d = dict(row)
    texto_en = d.get("text_en") or ""
    meta = {}
    bruto_corr = d.get("correction_json")
    if bruto_corr:
        try:
            corr = json.loads(bruto_corr) if isinstance(bruto_corr, str) else bruto_corr
        except (TypeError, ValueError):
            corr = None
        if isinstance(corr, dict):
            meta = corr
    if not meta.get("main_lang"):
        bruto_pt = d.get("text_pt_explicacao")
        if bruto_pt:
            try:
                parsed_pt = json.loads(bruto_pt)
            except (TypeError, ValueError):
                parsed_pt = None
            if isinstance(parsed_pt, dict):
                meta = parsed_pt
    if meta.get("main_lang") == "pt" and isinstance(meta.get("reply_pt"), str) and meta["reply_pt"].strip():
        return meta["reply_pt"].strip()
    return texto_en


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
    # (todo 9 (c0)) `nivel` é OPCIONAL: o PATCH com SÓ `meta_dia_min`
    # precisa chegar na rota (antes o FastAPI devolvia 422 "missing
    # body.nivel" antes de qualquer regra). A validação de conjunto
    # continua valendo quando o campo vem.
    nivel: str | None = None
    meta_dia_min: int | None = Field(default=None, gt=0)

    @field_validator("nivel")
    @classmethod
    def check_nivel(cls, v: str | None) -> str | None:
        if v is None:
            return None
        if v not in LEVELS:
            raise ValueError(f"nivel deve ser um de {LEVELS}")
        return v

    @field_validator("meta_dia_min", mode="before")
    @classmethod
    def check_meta_dia_min(cls, v):
        # `bool` é subclasse de `int` no Python: `True` viraria 1
        # minuto sem querer. Um booleano é payload malformado.
        if isinstance(v, bool):
            raise ValueError("meta_dia_min deve ser um inteiro positivo")
        return v


class MetaPatchRequest(BaseModel):
    # (todo 9 (d)) A META do dia é uma coisa SEPARADA da faixa de
    # trabalho: esta rota grava SÓ a meta (e o horário preferido de
    # estudo, quando o cliente envia) e NUNCA toca em `nivel`,
    # `level_source`, `level_reason` ou `level_history_json`.
    meta_dia_min: int | None = Field(default=None, gt=0)
    study_time_min: int | None = Field(default=None, gt=0)

    @field_validator("meta_dia_min", "study_time_min", mode="before")
    @classmethod
    def check_minutos(cls, v):
        # `bool` é subclasse de `int` no Python: `True` viraria 1
        # minuto sem querer. Um booleano é payload malformado.
        if isinstance(v, bool):
            raise ValueError("minutos devem ser um inteiro positivo")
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
    # R6 (aditivo): modo de conversa deste turno. Se vier e diferir do
    # salvo, persiste em user_prefs (troca no meio da conversa pela UI).
    conversation_mode: str | None = None
    # R7 (aditivo): id do turno no cliente (conversa continua). Reenvio
    # do MESMO turno (retry apos resposta perdida) devolve o desfecho
    # salvo SEM chamar o LLM de novo — ver _payload_deduplicado.
    client_turn_id: str | None = Field(default=None, max_length=64)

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

    @field_validator("conversation_mode", mode="before")
    @classmethod
    def check_conversation_mode(cls, v):
        if v is None or (isinstance(v, str) and not v.strip()):
            return None
        texto = str(v).strip()
        if texto not in CONVERSATION_MODES:
            raise ValueError(
                "conversation_mode deve ser 'aprender', 'praticar' ou 'imersao'"
            )
        return texto

    @field_validator("client_turn_id", mode="before")
    @classmethod
    def check_client_turn_id(cls, v):
        if v is None:
            return None
        texto = str(v).strip()
        if not texto:
            return None
        if len(texto) > 64:
            raise ValueError("client_turn_id deve ter no máximo 64 caracteres")
        return texto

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
    """Ajuste da FAIXA DE TRABALHO (e, opcionalmente, da meta do dia).

    (todo 9 (c)/(c0)) Os DOIS efeitos são SEPARADOS:
    - payload com `nivel` → **override manual**: grava a faixa, marca
      `level_source='manual'` (o motor adaptativo fica PAUSADO), grava o
      `level_reason` da pausa e **acrescenta** uma entrada em
      `level_history_json` com `reason='manual'` (a pausa NÃO apaga o
      histórico — ela é registrada como uma mudança);
    - payload com SÓ `meta_dia_min` → grava **apenas** a meta: `nivel`,
      `level_source`, `level_reason` e `level_history_json` ficam
      INTACTOS (regressão do bug antigo, que marcava manual para
      qualquer payload).
    """
    user_id = int(current_user["id"])
    if payload.nivel is None and payload.meta_dia_min is None:
        raise HTTPException(
            status_code=422,
            detail="Informe nível (faixa de trabalho) ou meta_dia_min (meta do dia).",
        )
    if payload.nivel is None:
        # SÓ a meta: a faixa NÃO é tocada (nem `nivel`, nem
        # `level_source`, nem `level_reason`, nem `level_history_json`).
        meta = _gravar_meta_dia_min(user_id, payload.meta_dia_min)
        return {"nivel": _nivel_persistido(user_id), "meta_dia_min": meta}

    # A faixa ANTERIOR é lida ANTES da gravação (o `from` do histórico
    # é de onde a faixa VEIO, não para onde ela vai).
    anterior = _nivel_persistido(user_id)
    db.set_user_learning(
        user_id,
        payload.nivel,
        payload.meta_dia_min,
        level_source="manual",
    )
    _registrar_override_manual(
        user_id,
        nivel_novo=payload.nivel,
        nivel_anterior=anterior,
    )
    row = db.get_user_learning(user_id)
    return {"nivel": payload.nivel, "meta_dia_min": int(row["meta_dia_min"])}


def _nivel_persistido(user_id: int) -> str | None:
    """A faixa CRUA gravada em `user_learning.nivel` (ou None).

    Diferente de `_user_nivel`: NÃO aplica o default `A1` — o
    default só é usado quando a linha ainda não existe (aí não há
    faixa para preservar).
    """
    row = db.get_user_learning(user_id)
    if row is None:
        return None
    nivel = row["nivel"]
    return str(nivel) if nivel else None


def _gravar_meta_dia_min(user_id: int, meta_dia_min: int | None) -> int:
    """Grava SÓ a meta do dia (todo 9 (c0)/(d)).

    UPDATE cirúrgico: `nivel`, `level_source`, `level_reason`,
    `level_history_json` e `placement_taken_at` NÃO são tocados — a
    meta do dia é uma coisa SEPARADA da faixa de trabalho. A linha
    ainda inexistente é criada com a faixa DEFAULT documentada (A1) e
    `level_source` NULL (nunca fingir placement/manual).
    """
    agora = db.utcnow_iso()
    with db.get_connection() as conn:
        with conn:
            if meta_dia_min is None:
                row = conn.execute(
                    "SELECT meta_dia_min FROM user_learning WHERE user_id = ?",
                    (int(user_id),),
                ).fetchone()
            else:
                cursor = conn.execute(
                    "UPDATE user_learning SET meta_dia_min = ?, atualizado_em = ?"
                    " WHERE user_id = ?",
                    (int(meta_dia_min), agora, int(user_id)),
                )
                row = conn.execute(
                    "SELECT meta_dia_min FROM user_learning WHERE user_id = ?",
                    (int(user_id),),
                ).fetchone()
                if row is None or cursor.rowcount == 0:
                    conn.execute(
                        "INSERT INTO user_learning (user_id, nivel, meta_dia_min,"
                        " criado_em, atualizado_em, level_source, placement_taken_at)"
                        " VALUES (?, ?, ?, ?, ?, NULL, NULL)",
                        (
                            int(user_id),
                            DEFAULT_LEVEL,
                            int(meta_dia_min),
                            agora,
                            agora,
                        ),
                    )
                    row = conn.execute(
                        "SELECT meta_dia_min FROM user_learning WHERE user_id = ?",
                        (int(user_id),),
                    ).fetchone()
    return int(row["meta_dia_min"]) if row is not None else db.META_DIA_MIN_DEFAULT


def _registrar_override_manual(
    user_id: int, *, nivel_novo: str, nivel_anterior: str | None
) -> None:
    """Grava o MOTIVO e o HISTÓRICO do ajuste manual (todo 9 (c)).

    O `level_source='manual'` (gravado por `db.set_user_learning`) já
    PAUSA o motor adaptativo — mas a pausa não pode APAGAR o histórico:
    a mudança do aluno é uma entrada do `level_history_json`, com o
    MESMO formato das entradas do motor (`from`, `to`, `at`, `reason`,
    `evidence`) e `reason='manual'`.

    `placement_taken_at` NÃO é tocado (o placement continua valendo) e o
    histórico existente é ACRESCENTADO (append-only), nunca reescrito.
    """
    now_iso = db.utcnow_iso()
    with db.get_connection() as conn:
        row = conn.execute(
            "SELECT nivel, level_history_json FROM user_learning WHERE user_id = ?",
            (int(user_id),),
        ).fetchone()
        if row is None:
            return
        historico = _historico_de_faixa(row["level_history_json"])
        historico.append(
            {
                "from": nivel_anterior,
                "to": nivel_novo,
                "at": now_iso,
                "reason": "manual",
                "evidence": {"origem": "ajuste manual do aluno"},
            }
        )
        with conn:
            conn.execute(
                "UPDATE user_learning SET level_reason = ?,"
                " level_updated_at = ?, level_history_json = ? WHERE user_id = ?",
                (
                    level.MOTIVO_PAUSA_MANUAL,
                    now_iso,
                    json.dumps(historico, ensure_ascii=False, sort_keys=True),
                    int(user_id),
                ),
            )


def _historico_de_faixa(bruto) -> list:
    """`level_history_json` parseado (append-only; lista tolerante)."""
    if not bruto:
        return []
    if isinstance(bruto, list):
        return list(bruto)
    try:
        dados = json.loads(bruto)
    except (TypeError, ValueError):
        return []
    return list(dados) if isinstance(dados, list) else []


@router.patch("/learning/meta")
def patch_meta(payload: MetaPatchRequest, current_user: dict = Depends(get_current_user)):
    """A META DO DIA (e o horário preferido de estudo) — SEM tocar a
    faixa de trabalho (todo 9 (d)).

    Grava **apenas** `user_learning.meta_dia_min` (e
    `user_prefs.study_time_min`, quando o cliente envia). `nivel`,
    `level_source`, `level_reason` e `level_history_json` ficam
    INTACTOS: editar a meta do dia nunca vira (nem desfaz) um override
    manual da faixa.
    """
    user_id = int(current_user["id"])
    if payload.meta_dia_min is None and payload.study_time_min is None:
        raise HTTPException(
            status_code=422,
            detail="Informe a meta diária em minutos (meta_dia_min) ou o tempo de estudo (study_time_min).",
        )

    meta = _gravar_meta_dia_min(user_id, payload.meta_dia_min)
    if payload.study_time_min is not None:
        _gravar_study_time_min(user_id, int(payload.study_time_min))
    return {
        "nivel": _nivel_persistido(user_id),
        "meta_dia_min": meta,
        "study_time_min": _study_time_min(user_id),
    }


def _study_time_min(user_id: int) -> int | None:
    """`user_prefs.study_time_min` gravado (ou None)."""
    try:
        with db.get_connection() as conn:
            row = conn.execute(
                "SELECT study_time_min FROM user_prefs WHERE user_id = ?",
                (int(user_id),),
            ).fetchone()
    except sqlite3.Error:
        return None
    if row is None:
        return None
    valor = row["study_time_min"]
    return int(valor) if valor is not None else None


def _gravar_study_time_min(user_id: int, minutos: int) -> None:
    """Grava `user_prefs.study_time_min` (coluna v10, aditiva).

    A coluna pode não existir em um banco pré-v10: aí o valor é
    IGNORADO (a rota da meta não pode virar 500 por causa de uma
    coluna ausente). A linha de `user_prefs` pode não existir ainda
    (o registro do aluno não a cria): o INSERT cria a linha com os
    DEFAULTS do schema (mesmo resultado de `db.upsert_user_prefs`).
    """
    try:
        with db.get_connection() as conn:
            with conn:
                conn.execute(
                    "INSERT INTO user_prefs (user_id, study_time_min) VALUES (?, ?)"
                    " ON CONFLICT (user_id) DO UPDATE SET"
                    " study_time_min = excluded.study_time_min",
                    (int(user_id), int(minutos)),
                )
    except sqlite3.Error:
        return


@router.get("/learning/path")
def learning_path(current_user: dict = Depends(get_current_user)):
    """**ROTA LEGADA (DEPRECADA)** — a trilha sequencial de unidades.

    Ela **continua existindo** (nao pode ser removida: o frontend
    antigo e `tests/test_redesign3.py` dependem dela), mas o status
    AUTORITATIVO da unidade e o derive de
    `GET /api/learning/units` (todo 8 (d)).

    O status dela deriva **apenas dos attempts LEGADOS**
    (`evidence_state IS NULL` OU `kind='manual_close'`): uma evidencia
    nova `verificada` (`kind='closed_item'`) NAO marca a unidade como
    `concluida` aqui. O filtro e aplicado DENTRO da selecao (antes do
    `MAX(id)`) para que a linha devolvida seja a tentativa **legada**
    mais recente por unidade — filtrar depois do `MAX(id)` faria a
    linha legada sumir e a rota mentiria.

    O `concluida` legado significa "unidade fechada pelo aluno", NAO
    mastery.
    """
    nivel = _user_nivel(current_user["id"])
    latest = db.get_latest_attempts_by_unit(current_user["id"], only_legacy=True)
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

    **ROTA LEGADA (DEPRECADA)** — ela continua existente (o frontend
    antigo pode chamar ate o todo 15), mas a autoridade do status da
    unidade e o derive de `GET /api/learning/units` (todo 8 (d)).

    O CONTRATO de `acertos`/`total` e PRESERVADO (compatibilidade com
    `GET /api/learning/path`, que deriva `concluida` por
    `total>0 and acertos>=total`): `completed` grava `acertos=1,total=1`
    e `started` grava `acertos=0,total=1`.

    A "entrega SEM nota" e feita por `kind='manual_close'` +
    `evidence_state='desconhecida'`: o autodeclarado NUNCA conta como
    acerto, retencao, bateria ou unidade `dominada` — a resposta traz o
    `unit_status` REAL (o derive) com a razao ("encerrada, nao
    verificada").
    """
    if payload.unit_id not in _ALL_UNITS:
        raise HTTPException(
            status_code=422, detail="unit_id não existe no currículo"
        )
    user_id = current_user["id"]
    latest = db.get_latest_attempts_by_unit(user_id, only_legacy=True).get(payload.unit_id)
    ja_concluida = (
        latest is not None
        and int(latest["total"]) > 0
        and int(latest["acertos"]) >= int(latest["total"])
    )
    if payload.status == "started" and ja_concluida:
        row = latest
    else:
        acertos = 1 if payload.status == "completed" else 0
        row = db.record_attempt(
            user_id, payload.unit_id, acertos, 1,
            evidence_state="desconhecida",
            kind="manual_close",
        )
    # O status de DOMINIO e o DERIVE (fonte unica: `app.scoring`) — o
    # autodeclarado nunca vira `dominada`.
    tentativas = db.get_connection().execute(
        "SELECT * FROM attempts WHERE user_id = ?", (int(user_id),)
    ).fetchall()
    derive = scoring.unit_mastery(payload.unit_id, [dict(r) for r in tentativas])
    unit_status = derive.get("status")
    return {
        "unit_id": payload.unit_id,
        "status": payload.status,
        "acertos": int(row["acertos"]),
        "total": int(row["total"]),
        "unit_status": unit_status,
        "motivo": (
            "encerrada, nao verificada"
            if unit_status != "dominada"
            else derive.get("motivo")
        ),
        "deprecated": True,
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
    raise HTTPException(status_code=404, detail="Não encontrado")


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
    conversation_mode=None,
):
    nivel = _user_nivel(user_id)
    estilo, apoio_pt, modo_salvo = _user_prefs_tutor(user_id)
    # R6: modo DESTE turno — o do payload (troca no meio da conversa)
    # ou o salvo; override de pedido em portugues so em turno normal.
    modo_turno = (
        conversation_mode
        if conversation_mode in CONVERSATION_MODES
        else modo_salvo
    )
    force_pt = (not opening) and pediu_portugues(message_en)
    # Todo 10: objetivo, meta diaria, familia-alvo e passo ativo entram
    # no prompt. Leitura tolerante: `goal` nulo/invalido cai em "sem
    # afinidade"; sem sessao/passo, o passo e `None` (a ordem curada do
    # curriculo vale).
    goal_aluno = _goal_do_aluno(user_id)
    meta_min = _meta_dia_min(user_id)
    familia_ativa = None
    if session_id is not None:
        try:
            familia_ativa = errors.session_family(user_id, session_id)
        except Exception:
            familia_ativa = None
    passo_ativo = _step_ativo_da_sessao(user_id, session_id)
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
                conversation_mode=modo_turno,
                force_pt=force_pt,
                goal=goal_aluno,
                meta_dia_min=meta_min,
                family=familia_ativa,
                step_id=passo_ativo,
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
        if row["role"] == "user":
            messages.append({"role": "user", "content": row["text_en"]})
        else:
            messages.append(
                {"role": "assistant", "content": _texto_historico_tutora(row)}
            )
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


def _payload_deduplicado(user_id, session_id, par) -> dict:
    """R7: reconstroi o payload do turno a partir das linhas salvas
    (aluno + tutora seguinte), sem nova chamada ao LLM. reply_pt/
    phrase_en/main_lang/repeat_en voltam dos metadados embutidos
    (correction_json com correcao; JSON em text_pt_explicacao sem),
    espelhando _texto_historico_tutora. new_vocab nao e persistido
    por mensagem: o reenvio devolve [] (o turno original ja o gravou).
    """
    user_row, assistant_row = par
    d = dict(assistant_row)
    meta = {}
    bruto_corr = d.get("correction_json")
    corr = None
    if bruto_corr:
        try:
            corr = json.loads(bruto_corr) if isinstance(bruto_corr, str) else bruto_corr
        except (TypeError, ValueError):
            corr = None
    if isinstance(corr, dict):
        meta = corr
    if not meta.get("main_lang"):
        bruto_pt = d.get("text_pt_explicacao")
        if bruto_pt:
            try:
                parsed_pt = json.loads(bruto_pt)
            except (TypeError, ValueError):
                parsed_pt = None
            if isinstance(parsed_pt, dict):
                meta = parsed_pt
    correction = None
    if isinstance(corr, dict) and (corr.get("corrected") or corr.get("explanation_pt")):
        correction = {
            "original": corr.get("original"),
            "corrected": corr.get("corrected"),
            "explanation_pt": corr.get("explanation_pt"),
        }
    reply_pt = meta.get("reply_pt") if isinstance(meta.get("reply_pt"), str) else None
    phrase_en = meta.get("phrase_en") if isinstance(meta.get("phrase_en"), dict) else None
    repeat_en = meta.get("repeat_en") if isinstance(meta.get("repeat_en"), str) else None
    if correction is None:
        # Texto legado em text_pt_explicacao (sem metadados): vira
        # correcao so-historico como renderizarHistorico fazia; aqui
        # o desfecho devolvido no reenvio mantem correction limpo.
        repeat_en = None
    main_lang = meta.get("main_lang") if meta.get("main_lang") in ("pt", "en") else None
    texto_en = d.get("text_en") or ""
    if main_lang == "pt" and reply_pt:
        main_text = reply_pt
        reply_en = None if texto_en == reply_pt else texto_en
    elif main_lang == "en":
        main_text = texto_en
        reply_en = texto_en
    elif reply_pt:
        main_lang, main_text = "pt", reply_pt
        reply_en = None if texto_en == reply_pt else texto_en
    else:
        main_lang = "en"
        main_text = texto_en
        reply_en = texto_en
    _, _, modo_salvo = _user_prefs_tutor(user_id)
    return {
        "session_id": session_id,
        "reply_en": reply_en,
        "reply_pt": reply_pt,
        "phrase_en": phrase_en,
        "correction": correction,
        "repeat_en": repeat_en,
        "new_vocab": [],
        "conversation_mode": modo_salvo,
        "main_lang": main_lang,
        "main_text": main_text,
        # O nivel nunca muda por sugestao do LLM (regra: o `level_
        # suggestion` e lido e descartado).
        "level_suggestion": None,
        "level_suggestion_applied": False,
        "user_message_id": user_row["id"],
        "assistant_message_id": assistant_row["id"],
        "deduplicated": True,
    }


# R7-fix: serializa SOMENTE o mesmo (user, sessao, client_turn_id) do
# lookup de dedupe ate o save. Dois POSTs concorrentes do mesmo turno
# (burlando o lock da UI): o segundo espera, re-checa o banco e sai
# deduplicado SEM chamar o LLM de novo. Turnos diferentes (outra
# chave) seguem em paralelo. Refcount + remocao evitam vazamento de
# locks por turno uuid.
_R7_TURN_LOCKS = {}
_R7_TURN_LOCKS_GUARD = threading.Lock()


@contextlib.contextmanager
def _client_turn_lock(chave):
    with _R7_TURN_LOCKS_GUARD:
        entrada = _R7_TURN_LOCKS.get(chave)
        if entrada is None:
            entrada = [threading.Lock(), 0]
            _R7_TURN_LOCKS[chave] = entrada
        entrada[1] += 1
    try:
        with entrada[0]:
            yield
    finally:
        with _R7_TURN_LOCKS_GUARD:
            entrada[1] -= 1
            if entrada[1] <= 0:
                _R7_TURN_LOCKS.pop(chave, None)


def _dedupe_hit(user_id, session_id, client_turn_id):
    """Payload deduplicado se o par aluno+tutora ja esta salvo."""
    par = db.find_turn_by_client_id(user_id, session_id, client_turn_id)
    if par is not None and par[1] is not None:
        return _payload_deduplicado(user_id, session_id, par)
    return None


def _dedupe_hit_wait(user_id, session_id, client_turn_id, tentativas=50):
    """Espera breve pelo par do vencedor apos um IntegrityError de
    corrida (outro processo/worker salvou entre o lookup e o save).
    Sem linha do aluno = nao era a nossa corrida -> None (o erro
    original propaga); aluno sem tutora ainda = segue esperando."""
    for _ in range(tentativas):
        hit = _dedupe_hit(user_id, session_id, client_turn_id)
        if hit is not None:
            return hit
        par = db.find_turn_by_client_id(user_id, session_id, client_turn_id)
        if par is None:
            return None
        time.sleep(0.1)
    return _dedupe_hit(user_id, session_id, client_turn_id)


def _vincular_sessao_ao_item(user_id: int, session_id, unit, payload) -> None:
    """Grava o `unit_id`/`step_id` do chat na `learning_sessions`.

    Todo 8 (e). As REGRAS:

    - a sessao de PLANO (com `plan_id` preenchido) e a sessao do dia:
      o chat grava o `unit_id` da conversa (o da unidade do chat) e o
      `step_id` ATIVO do plano (o passo em execucao — o chat nao
      inventa um passo);
    - o chat legado NAO grava `status`: as transicoes de status sao
      RESERVADAS ao ciclo do plano (`plan/start` -> `em_andamento`,
      `plan/finish` -> `encerrada`/`abandonada`);
    - uma sessao de chat AVULSA (sem `plan_id`) fica com
      `status='em_andamento'` e SEM `plan_id` — e o `plan_id` vazio que
      a distingue da sessao de plano (ela nao aparece no
      `plan/current`, nao e encerrada pelo rollover, nao e avaliada
      pela faixa e nao consome janela de avaliacao).

    A gravacao e TOLERANTE: banco pre-v10 (sem as colunas) ou erro de
    SQL nao derrubam o chat (a conversa ja foi salva).
    """
    if session_id is None:
        return
    unit_id = None
    if unit is not None:
        unit_id = str(unit.get("id") or "") or None
    elif payload.lesson_unit_id is not None:
        unit_id = str(payload.lesson_unit_id)
    try:
        with db.get_connection() as conn:
            linha = conn.execute(
                "SELECT plan_id, step_id FROM learning_sessions"
                " WHERE id = ? AND user_id = ?",
                (int(session_id), int(user_id)),
            ).fetchone()
            if linha is None:
                return
            eh_de_plano = bool(linha["plan_id"])
            # O `step_id` e o do PLANO (o chat nao inventa um passo): o
            # da sessao de chat avulsa fica vazio.
            step_id = str(linha["step_id"]) if eh_de_plano and linha["step_id"] else None
            with conn:
                conn.execute(
                    "UPDATE learning_sessions SET unit_id = COALESCE(?, unit_id),"
                    " step_id = COALESCE(?, step_id), atualizado_em = ?"
                    " WHERE id = ? AND user_id = ?",
                    (
                        unit_id,
                        step_id,
                        db.utcnow_iso(),
                        int(session_id),
                        int(user_id),
                    ),
                )
    except sqlite3.Error:
        # TOLERANTE: o vinculo e um extra — nunca derruba o chat.
        return


def _process_chat(user_id: int, payload: ChatRequest) -> dict:
    """Chat completo (vale p/ JSON e SSE): valida, chama o LLM, salva
    aluno+tutora, grava new_vocab e devolve o payload final unico.

    R7-fix (corrida): com session_id + client_turn_id, o trecho
    lookup->LLM->save roda sob lock por (user, sessao, turno) e o save
    e atomico (db.add_message_pair); quem perde a corrida devolve o
    payload deduplicado (200), nunca 500 por UNIQUE."""
    # Ordem: sessao existente (404) -> dedupe -> unidade (422) ->
    # criar sessao. Assim um 422 nunca deixa sessao orfa p/ tras.
    session_id = None
    if payload.session_id is not None:
        session = db.get_session(user_id, payload.session_id)
        if session is None:
            _not_found()
        session_id = session["id"]

    # R7 dedupe: mesmo client_turn_id ja salvo NESTA sessao devolve o
    # desfecho armazenado, sem LLM e sem mensagens novas. So com
    # session_id (a chave e (session_id, client_turn_id)); sem ele o
    # fluxo segue o normal (1o turno: o cliente guarda o session_id
    # da 1a resposta e so entao retries deduplicam no servidor).
    if session_id is not None and payload.client_turn_id and not payload.opening:
        hit = _dedupe_hit(user_id, session_id, payload.client_turn_id)
        if hit is not None:
            return hit
        with _client_turn_lock((user_id, session_id, payload.client_turn_id)):
            hit = _dedupe_hit(user_id, session_id, payload.client_turn_id)
            if hit is not None:
                return hit
            return _process_chat_fresh(user_id, payload, session_id)
    return _process_chat_fresh(user_id, payload, session_id)


def _process_chat_fresh(user_id: int, payload: ChatRequest, session_id) -> dict:
    """Corpo pos-dedupe do chat (validacoes, LLM, save do par).

    session_id ja resolvido pelo wrapper (None = criar apos o LLM).
    Direto daqui (sem o lock) um IntegrityError unico no save vira
    dedupe via _dedupe_hit_wait — comportamento testado a parte.
    """
    unit = None
    if payload.lesson_unit_id is not None:
        unit = _ALL_UNITS.get(payload.lesson_unit_id)
        if unit is None:
            raise HTTPException(
                status_code=422, detail="lesson_unit_id não existe no currículo"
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
            status_code=422, detail="Escreva ou grave uma mensagem antes de enviá-la."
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
        conversation_mode=payload.conversation_mode,
    )
    try:
        result = call_tutor_llm(messages, family=_familia_da_sessao(user_id, session_id))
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

    # R6: modo efetivo deste turno + persistencia da troca vinda no
    # payload DEPOIS de resposta valida do LLM (502 nao grava nada).
    _, _, modo_salvo = _user_prefs_tutor(user_id)
    modo_turno = (
        payload.conversation_mode
        if payload.conversation_mode in CONVERSATION_MODES
        else modo_salvo
    )
    if payload.conversation_mode and payload.conversation_mode != modo_salvo:
        db.upsert_user_prefs(user_id, conversation_mode=payload.conversation_mode)
    force_pt = (not payload.opening) and pediu_portugues(payload.message_en)
    reply_en = result.get("reply_en")
    reply_pt = result.get("reply_pt")
    phrase_en = result.get("phrase_en")
    # Idioma PRINCIPAL deste turno: aprender/override -> PT; demais EN.
    # Se o lado preferido veio null, o outro lado vira o principal.
    quer_pt = modo_turno == "aprender" or force_pt
    if quer_pt and reply_pt:
        main_lang, main_text = "pt", reply_pt
    elif not quer_pt and reply_en:
        main_lang, main_text = "en", reply_en
    elif reply_pt:
        main_lang, main_text = "pt", reply_pt
    else:
        main_lang, main_text = "en", reply_en or ""

    correction = result["correction"]
    explanation_pt = correction["explanation_pt"] if correction else None
    # R3+R6: repeat_en/reply_pt/phrase_en/main_lang EMBUTIDOS na
    # correcao salva (historico le correction_json); so quando presentes.
    repeat_en = result.get("repeat_en")
    if correction is not None:
        correction = dict(correction)
        if repeat_en:
            correction["repeat_en"] = repeat_en
        if reply_pt:
            correction["reply_pt"] = reply_pt
        if phrase_en:
            correction["phrase_en"] = phrase_en
        correction["main_lang"] = main_lang
    # Sem correcao, reply_pt/phrase/main_lang (quando ha PT ou frase)
    # vao como metadados JSON em text_pt_explicacao — o historico e o
    # prompt dos proximos turnos releem daqui, sem inflar correcoes.
    texto_pt_salvo = explanation_pt
    if correction is None and (reply_pt or phrase_en):
        texto_pt_salvo = json.dumps(
            {
                "reply_pt": reply_pt,
                "phrase_en": phrase_en,
                "main_lang": main_lang,
            },
            ensure_ascii=False,
        )
    # R7/R7-fix: par aluno+tutora numa transacao so (db.add_message_pair);
    # text_en da tutora e NOT NULL (legado): reply_en quando existe;
    # senao o texto principal (PT em aprender/override). Abertura nao
    # tem fala do aluno salva, portanto nao carrega turno.
    try:
        user_row, assistant_row = db.add_message_pair(
            session_id,
            user_id,
            None if payload.opening else payload.message_en,
            reply_en if reply_en is not None else main_text,
            correction=correction,
            text_pt_explicacao=texto_pt_salvo,
            client_turn_id=None if payload.opening else payload.client_turn_id,
        )
    except sqlite3.IntegrityError:
        # Corrida (lock burlado por outro processo/worker): o par
        # vencedor ja existe e o nosso rollback nao gravou nada —
        # devolve o desfecho dele deduplicado, nunca 500.
        if payload.client_turn_id and not payload.opening:
            hit = _dedupe_hit_wait(user_id, session_id, payload.client_turn_id)
            if hit is not None:
                return hit
        raise
    # Todo 8 (e): o vinculo da sessao com a UNIDADE e o PASSO ativo.
    # A sessao de PLANO (com `plan_id`) recebe o `unit_id`/`step_id` do
    # item em execucao; o chat legado NAO grava `status` (as transicoes
    # de status sao RESERVADAS ao ciclo do plano: `plan/start` ->
    # `em_andamento`, `plan/finish` -> `encerrada`/`abandonada`).
    # Uma sessao de chat AVULSA (sem `plan_id`) fica com
    # `status='em_andamento'` e SEM `plan_id` — e isso que a distingue:
    # ela nao aparece no `plan/current`, nao e encerrada pelo rollover,
    # nao e avaliada pela faixa e nao consome janela de avaliacao.
    _vincular_sessao_ao_item(user_id, session_id, unit, payload)
    # Teto REAL do `new_vocab` em Python (`SRS_LLM_NEW_VOCAB_CAP`): o
    # prompt pede 0-3, mas quem limita e o servidor — o LLM nao decide
    # quantas palavras entram no SRS.
    new_vocab = list(result["new_vocab"])[:SRS_LLM_NEW_VOCAB_CAP]
    for item in new_vocab:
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
        "reply_en": reply_en,
        "reply_pt": reply_pt,
        "phrase_en": phrase_en,
        "correction": correction,
        "repeat_en": repeat_en,
        "new_vocab": new_vocab,
        "conversation_mode": modo_turno,
        "main_lang": main_lang,
        "main_text": main_text,
        # O LLM NUNCA muda o nivel do aluno: a sugestao e lida e
        # descartada, e o campo explicito deixa o descarte visivel.
        "level_suggestion": result.get("level_suggestion"),
        "level_suggestion_applied": False,
        "user_message_id": user_row["id"] if user_row is not None else None,
        "assistant_message_id": assistant_row["id"],
    }


def _sse_events(payload: dict):
    # R6: tokens do texto PRINCIPAL do turno (PT em aprender/override).
    principal = payload.get("main_text")
    if not principal:
        if payload.get("main_lang") == "pt":
            principal = payload.get("reply_pt") or payload.get("reply_en") or ""
        else:
            principal = payload.get("reply_en") or payload.get("reply_pt") or ""
    words = principal.split(" ")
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
