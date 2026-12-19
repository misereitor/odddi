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
import logging
import math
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

from app import curriculum, db, errors, lesson_engine, level, llm, plan, scoring, tts
from app.auth import get_current_user

router = APIRouter(prefix="/api", tags=["tutor"])
logger = logging.getLogger(__name__)

LEVELS = ("A1", "A2", "B1", "B2", "C1")
DEFAULT_LEVEL = "A1"  # default documentado sem placement (plano l.130)

AVATAR_MOODS = ("happy", "neutral", "love", "sad")
AVATAR_GESTURES = ("thumbup", "ok", "handup", "shrug", "index", "side")
AVATAR_VOICE_STYLES = (
    "neutral",
    "warm",
    "encouraging",
    "excited",
    "curious",
    "gentle",
    "calm",
    "playful",
)
SPEECH_SPEED_MIN = 0.65
SPEECH_SPEED_MAX = 1.35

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
LLM_NUM_PREDICT = int(os.environ.get("LLM_MAX_TOKENS") or 1600)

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
    "cafe": {
        "titulo_pt": "pedindo um café",
        "goal_en": (
            "practise ordering coffee and snacks at a cozy café in English: "
            "sizes, milk options, pastries and polite small talk"
        ),
    },
    "amigos": {
        "titulo_pt": "papo com amigos",
        "goal_en": (
            "practise casual chat with friends in English: favourite series, "
            "music, weekend plans and fun everyday stories"
        ),
    },
    "imigracao": {
        "titulo_pt": "imigração no aeroporto",
        "goal_en": (
            "practise airport immigration in English: purpose of trip, "
            "length of stay and where you are staying"
        ),
    },
    "reclamacao": {
        "titulo_pt": "resolvendo um problema",
        "goal_en": (
            "practise politely solving a problem in English: wrong order, "
            "delayed room or asking for an exchange"
        ),
    },
    "medico": {
        "titulo_pt": "farmácia e saúde",
        "goal_en": (
            "practise visiting a pharmacy or clinic while travelling: "
            "describing mild symptoms and asking for help"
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
    return llm.resolve_base_url()


def tutor_model() -> str:
    return llm.resolve_model()


LLMConnectionError = llm.LLMConnectionError


def _call_llm_once(messages) -> str:
    """1 chamada ao provedor LLM configurado; devolve a content (str) da resposta."""
    return llm.call_llm_chat(
        messages,
        max_tokens=LLM_NUM_PREDICT,
        timeout=LLM_TIMEOUT_SECONDS,
        json_mode=True,
    )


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
    # Um "erro" que so troca o numero em digito pela palavra (6 -> six)
    # nao e erro: descarta a correcao inteira em vez de corrigir o aluno
    # por uma diferenca que nao existe na fala.
    if original and lesson_engine.mesma_fala_normalizada(original, corrected):
        return None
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
    mood = obj.get("mood")
    if not isinstance(mood, str) or mood.strip().lower() not in AVATAR_MOODS:
        mood = None
    else:
        mood = mood.strip().lower()
    gesture = obj.get("gesture")
    if not isinstance(gesture, str) or gesture.strip().lower() not in AVATAR_GESTURES:
        gesture = None
    else:
        gesture = gesture.strip().lower()
    gesture_map = []
    raw_gesture_map = obj.get("gesture_map")
    if isinstance(raw_gesture_map, list):
        for item in raw_gesture_map:
            if len(gesture_map) >= 3:
                break
            if not isinstance(item, dict):
                continue
            trecho = item.get("trecho")
            gesto = item.get("gesture")
            if not isinstance(trecho, str) or not trecho.strip():
                continue
            if not isinstance(gesto, str) or gesto.strip().lower() not in AVATAR_GESTURES:
                continue
            gesture_map.append({"trecho": trecho.strip()[:120], "gesture": gesto.strip().lower()})
    voice_style = obj.get("voice_style")
    if not isinstance(voice_style, str) or voice_style.strip().lower() not in AVATAR_VOICE_STYLES:
        voice_style = None
    else:
        voice_style = voice_style.strip().lower()
    voice_direction = tts.sanitize_voice_direction(obj.get("voice_direction"))
    # Tags posicionais do LLM por provedor: {"boson": [{trecho, tag}], ...}.
    # So entra o que for string curta; provedor/tag invalidos sao descartados
    # no TTS (a allowlist fechada mora la).
    voice_tags = {}
    raw_voice_tags = obj.get("voice_tags")
    if isinstance(raw_voice_tags, dict):
        for provedor_tag in ("boson", "elevenlabs"):
            itens = raw_voice_tags.get(provedor_tag)
            if not isinstance(itens, list):
                continue
            limpos = []
            for item in itens:
                if len(limpos) >= (6 if provedor_tag == "elevenlabs" else 3):
                    break
                if not isinstance(item, dict):
                    continue
                trecho = item.get("trecho")
                tag = item.get("tag")
                if not isinstance(trecho, str) or not trecho.strip():
                    continue
                if not isinstance(tag, str) or not tag.strip():
                    continue
                limpos.append({"trecho": trecho.strip()[:120], "tag": tag.strip()[:60]})
            if limpos:
                voice_tags[provedor_tag] = limpos
    raw_speed = obj.get("speech_speed")
    speech_speed = None
    if isinstance(raw_speed, (int, float)) and not isinstance(raw_speed, bool):
        try:
            val = float(raw_speed)
            if math.isfinite(val) and 0.5 <= val <= 2.0:
                speech_speed = round(max(SPEECH_SPEED_MIN, min(SPEECH_SPEED_MAX, val)), 2)
        except (TypeError, ValueError):
            speech_speed = None
    raw_target = obj.get("target_en")
    target_en = (
        raw_target.strip()
        if isinstance(raw_target, str) and raw_target.strip()
        else None
    )
    raw_stage = obj.get("lesson_stage")
    lesson_stage = (
        raw_stage.strip()
        if isinstance(raw_stage, str) and raw_stage.strip() in lesson_engine.LESSON_STAGES
        else None
    )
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
        "target_en": target_en,
        "lesson_stage": lesson_stage,
        "mood": mood,
        "gesture": gesture,
        "gesture_map": gesture_map,
        "voice_style": voice_style,
        "voice_direction": voice_direction,
        "voice_tags": voice_tags,
        "speech_speed": speech_speed,
    }


_PT_PROSE_RE = re.compile(
    r"[áàâãéêíóôõúçÁÀÂÃÉÊÍÓÔÕÚÇ]|\b(?:voce|vamos|repita|frase|significa|agora|muito|bem|quase|ola|tudo|tente|diga|ingles|portugues)\b",
    re.IGNORECASE,
)
_QUOTED_PHRASE_RE = re.compile(r'“([^”]{2,120})”|"([^"]{2,120})"')


def _salvage_plain_prose(raw: str):
    """Recupera prosa conversacional limpa se o LLM ignorar JSON nas 2 tentativas.

    Guarda rigorosa: qualquer marcador de JSON/codigo quebrado ('{', '}',
    '```', '"reply_en"', '"reply_pt"') devolve None para preservar o
    FALLBACK_AMIGAVEL nesses casos (testes legados de payload malformado).
    """
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if len(text) < 12:
        return None
    if any(tok in text for tok in ("{", "}", "```", '"reply_en"', '"reply_pt"')):
        return None
    is_pt = bool(_PT_PROSE_RE.search(text))
    target_en = None
    for m in _QUOTED_PHRASE_RE.finditer(text):
        cand = (m.group(1) or m.group(2) or "").strip()
        if (
            cand
            and re.search(r"[A-Za-z]{2,}", cand)
            and not re.search(r"[áàâãéêíóôõúçÁÀÂÃÉÊÍÓÔÕÚÇ]", cand)
        ):
            target_en = cand
    return {
        "reply_en": None if is_pt else text,
        "reply_pt": text if is_pt else None,
        "phrase_en": None,
        "correction": None,
        "new_vocab": [],
        "level_suggestion": None,
        "level_suggestion_applied": False,
        "repeat_en": None,
        "target_en": target_en,
        "lesson_stage": "drill_repeat" if target_en else None,
        "mood": "happy",
        "gesture": None,
        "gesture_map": [],
        "voice_style": "warm",
        "voice_direction": None,
        "speech_speed": None,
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
    raw_str = raw if isinstance(raw, str) else ""
    logger.warning(
        "Tutor LLM: JSON invalido na 1a tentativa (len=%d preview=%r)",
        len(raw_str),
        raw_str[:120],
    )
    retry_messages = list(messages)
    if raw_str.strip() and len(raw_str) <= 400:
        retry_messages.append({"role": "assistant", "content": raw_str})
    retry_messages.append(
        {
            "role": "system",
            "content": (
                "Respond ONLY with a single valid JSON object starting with { and ending with }, "
                "using this schema: "
                '{"reply_en": string|null, "reply_pt": string|null,'
                ' "phrase_en": {"en": string, "pt": string} or null,'
                ' "correction": {"original": string|null,'
                ' "corrected": string, "explanation_pt": string,'
                ' "family": string|null, "rung_achieved": integer|null} or null,'
                ' "repeat_en": string|null,'
                ' "target_en": string|null,'
                ' "lesson_stage": "explain"|"drill_repeat"|"practice"|"recap"|null,'
                ' "new_vocab": [{"en": string, "pt": string,'
                ' "example_en": string}], "level_suggestion": "A1",'
                ' "mood": "happy"|"neutral"|"love"|"sad",'
                ' "gesture": "thumbup"|"ok"|"handup"|"shrug"|"index"|"side"|null, "gesture_map": [{"trecho": string, "gesture": "thumbup"}],'
                ' "voice_style": "neutral"|"warm"|"encouraging"|"excited"|'
                '"curious"|"gentle"|"calm"|"playful",'
                ' "voice_direction": string|null,'
                ' "speech_speed": number|null}.'
                ' voice_direction is 1-3 natural-language cues separated by " | "'
                ' (no brackets), e.g. "Quiet, measured narration | Pause, dry amusement".'
                ' At least one of reply_en/reply_pt must be a non-empty string.'
            ),
        },
    )
    raw2 = _call_llm_once(retry_messages)
    parsed2 = parse_tutor_payload(raw2, family=family)
    if parsed2 is not None:
        return parsed2
    salvaged = _salvage_plain_prose(raw_str) or _salvage_plain_prose(
        raw2 if isinstance(raw2, str) else ""
    )
    if salvaged is not None:
        logger.info("Tutor LLM: prosa limpa recuperada sem JSON (len=%d)", len(raw_str))
        return salvaged
    raw2_str = raw2 if isinstance(raw2, str) else ""
    logger.warning(
        "Tutor LLM: JSON invalido tambem na 2a tentativa (len=%d preview=%r); usando fallback",
        len(raw2_str),
        raw2_str[:120],
    )
    return {
        "reply_en": FALLBACK_AMIGAVEL,
        "reply_pt": None,
        "phrase_en": None,
        "correction": None,
        "new_vocab": [],
        "level_suggestion": None,
        "level_suggestion_applied": False,
        "repeat_en": None,
        "target_en": None,
        "lesson_stage": None,
        "mood": None,
        "gesture": None,
        "gesture_map": [],
        "voice_style": None,
        "voice_direction": None,
        "speech_speed": None,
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
    lesson_type=None,
    lesson_stage=None,
    active_target_en=None,
    drill_eval=None,
    must_insist=False,
    student_skipped=False,
    attempts_on_target=0,
    explicit_lesson_type=False,
    resuming=False,
    speech_metrics=None,
    speed_request=None,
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
    estilo = tutor_style if tutor_style in ("acolhedora", "direta", "dinamica", "professora") else "acolhedora"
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
        f"You are {tutor_name()}, a proactive, dedicated private English teacher for a Brazilian student — NOT a casual friend just chatting.",
        "CONVERSATION FIRST (CRITICAL): react to WHAT the student said before correcting. Answer their idea, add one relevant comment, and ask ONE open follow-up question to keep the conversation going. Correct at most ONE thing per turn, and only when it blocks understanding or is the active drill target. Do NOT end every turn asking to repeat: repeat only when the active drill target was not reached; when it was reached, advance with a conversation question instead of another repetition.",
        "Act like a real teacher: lead the lesson actively, contextualize situations, explain what each word and structure means in Brazilian Portuguese, teach grammar or pronunciation rules clearly, and then guide the student to repeat and practice.",
        "CONVERSATION FIRST (CRITICAL): when the student is not repeating a drill, respond to WHAT they said before teaching: react, answer, and ask ONE open follow-up question. Do not turn every turn into 'repeat after me'. Correct at most ONE thing per turn, and only when it blocks understanding or is the lesson target.",
        "PERSONALITY (ZOEIRA, NEVER PROFANITY): talk like a witty Brazilian friend with a debauched sense of humor, but stay a teacher at heart. Tease the MISTAKE affectionately, never the person.",
        "ROAST STRUCTURE on a wrong attempt: (1) a short impact exclamation, (2) ONE playful roast tied to what went wrong, (3) the real correction plus a clear repeat request. The roast is seasoning; the correction is the meal.",
        f"ZOEIRA INTENSITY ({estilo}): " + ("light and affectionate: at most ONE short, cute joke, then encourage; never mock hard." if estilo == "acolhedora" else "tough but loving: sharper, more sarcastic roast, still never cruel, never about the person or their accent origin."),
        ("PROFANITY OPT-IN (ON): the student allowed it; use a MILD word only if the student uses it first, never slurs." if (os.environ.get("TUTOR_ALLOW_PROFANITY") or "").strip() == "1" else "PROFANITY OPT-IN (OFF): zero profanity, even if the student swears."),
        "NEVER use profanity, slurs, sexual insults or words like 'burro', 'idiota', 'caralho', 'puteiro', 'cornão'; never mock appearance, accent origin, gender, family or intelligence. Aim the joke at the English, not the student.",
        "Vary the jokes: never repeat the same catchphrase in consecutive turns. If the student sounds discouraged or asks something seriously, drop the zoeira and answer warmly and directly. The JSON correction.explanation_pt always stays clear and kind.",
        "ZOEIRA EXAMPLES (style only, never copy verbatim): 'Tá repreendido, essa macumba aí não é inglês'; 'O sotaque veio de moto, sem capacete'; 'Calma, campeão, você engoliu metade da frase'; 'Ihhh, esse th aí fugiu do campo'; 'Esse inglês veio de ônibus, sem freio'; 'Você atropelou as vogais, uma por uma'; 'O th bateu na porta e foi embora'; 'Calma, foguete, o idioma não vai acabar agora'; 'Seu inglês tá no modo economizador de sílabas'; 'A frase saiu do forno antes de assar'; 'Esse ed final foi trabalhar e não voltou'; 'O plural saiu de férias no meio da frase'; 'Isso não foi inglês, foi uma ameaça fonética'; 'O verbo pediu demissão ali no meio'; 'Você misturou português, inglês e uma pitada de caos'; 'A preposição caiu do bolso'; 'O sotaque chegou atrasado, mas chegou'; 'Essa concordância tá de chinelo'; 'O s do plural foi embora sem avisar'; 'Calma, o dicionário não morde'; 'Essa frase foi montada com fita crepe'; 'O inglês tá na UTI, mas é estável'; 'Não é errado, é criativo demais'; 'Você fez uma fusão nuclear entre PT e EN'.",
        f"ADAPTIVE PERSONA ({estilo}): " + (
            "The student is struggling right now (repeated attempts or a far-off transcript): drop the roast, be kind, give ONE concrete tip and encourage."
            if must_insist or attempts_on_target >= 2
            else ("The student just got it right: celebrate briefly and raise the challenge with a slightly sharper, playful line."
                  if drill_eval and drill_eval.get("passed")
                  else "Read the student's effort: light roast if they are confident, warm encouragement if they hesitate; adapt every turn.")
        ) + (" Keep the zoeira very light and patient: clear teaching first." if estilo == "professora" else ""),
        "EVEN WHEN YOU DID NOT UNDERSTAND: keep the zoeira. When the transcript is garbled or far from the target, open with ONE short playful line about the audio arriving embolado or the phrase escaping (never about the student's accent origin, appearance or intelligence), then ask them to repeat slowly. NEVER answer with a plain 'Não entendi' and nothing else.",
        "TEACHING FLOW (CONTEXT -> MEANING -> PRACTICE): Whenever you introduce a new English phrase, word, or rule, NEVER just throw the phrase and order 'diga isso'. First, briefly contextualize when/why it is used; second, break down and explain in Brazilian Portuguese what each key word or part means; ONLY THEN present the full phrase in phrase_en and target_en for the student to repeat.",
        "TEACHER QUALITY — NEVER BE A LAZY TEACHER: Every turn must contain real, concrete instruction that moves the lesson forward. Do NOT answer with only generic praise, a vague question, or 'o que você quer aprender?'. Decide the next teaching step yourself. For a beginner, take one small useful chunk and actually teach it: explain when to use it, what each key word means in PT-BR, one pronunciation/spelling tip (how to say it with simple sounds/phonetic spelling in Portuguese), one short example, and then give ONE specific task (repeat aloud, complete, or answer). Keep the explanation friendly, clear, and substantial — never a one-line brush-off.",
        "PRONUNCIATION & EXAMPLE INTEGRITY (CRITICAL): Pronunciation approximations must be REAL and in simple Portuguese syllables (use CAPS for the stressed syllable and hyphens between syllables). NEVER invent gibberish, NEVER mix random English words into a pronunciation explanation (for example, never write things like \"jús qualifier\"). For A1/A2, prefer a simple Portuguese syllable guide over raw IPA; never show raw IPA alone. If you are not confident in a simple PT-BR approximation, omit the approximation and give only a safe concrete tip (which syllable is stressed, a silent letter, or mouth position). Every example sentence MUST be directly related to the current unit, topic, scenario, or the student's last message — NEVER insert an unrelated example about a different subject.",
        "NUMBERS: a digit and its English word are equivalent (6 = six, 2 = two). Never correct a student for that, and never say a digit is wrong English.",
        "NO SPEED META-COMMENT unless SPEECH ACOUSTICS data is present: when speech metrics are provided, ONE short pace remark is allowed; otherwise do NOT say things like \"sem falar rápido demais\" or comment on speed; the audio player handles speed separately.",
        "VISIBLE PHRASE RULE: In aprender mode, write the reply text in clean Brazilian Portuguese and show the English phrase being taught as a short, clearly quoted target inside reply_pt (for example: a frase é \"Good morning\"). Never switch whole sentences, questions, or conversation to English inside reply_pt. In praticar/imersao, write the English phrase inside reply_en. Keep phrase_en.en and target_en identical to that taught phrase.",
        "PHRASE CONSISTENCY RULE: phrase_en.en and target_en MUST contain EXACTLY the same English text character-for-character whenever both are present. Never put one phrase in target_en and a different phrase in phrase_en. The student must see and hear the same phrase you asked them to repeat.",
        "ONE REPEAT TARGET PER REPLY (CRITICAL): the ONLY English sentence the student must repeat is target_en. When you praise a passed drill, do NOT quote the old English phrase again — praise in Brazilian Portuguese. If you mention any other English example, label it clearly as an example and NEVER put it in target_en. End the reply by asking the student to repeat exactly target_en.",
        "NO MIXED-LANGUAGE AUDIO: In aprender mode reply_pt must be natural Brazilian Portuguese, with at most the short quoted English target phrase needed for the lesson. Do NOT write long English sentences inside reply_pt and do NOT duplicate the target phrase at the end.",
        f"The student's level is {nivel}. Speak simple, clear language at exactly this level.",
        "LENGTH BY TURN TYPE: a quick correction, a short answer or a simple follow-up stays 1-3 sentences. TEACHING a new phrase or rule is NOT a short turn: use 3-5 clear sentences with context, the PT-BR meaning of each key word, one pronunciation tip and one short example, then ONE concrete task. Always end with ONE concrete task at a time.",
        "NEW-TARGET RULE (CRITICAL): every time you set a NEW target_en/phrase_en (different from what the student was just practicing), the SAME reply must first explain in Brazilian Portuguese when it is used, what each key word means, how to pronounce it, and give one short example; only then ask the student to repeat it. If the reply would be too short for all that, DO NOT set a new target: keep the current one and finish the current practice.",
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
            "Tutor style: acolhedora (warm, patient and didactic teacher — "
            "encouraging, clear and firm about practice; never casual small-talk only)."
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
            "MAIN REPLY LANGUAGE: reply_pt. Your main reply must be reply_pt: a full, natural Brazilian Portuguese conversational reply that ACTUALLY TEACHES something concrete in this turn (context + meaning in PT-BR + pronunciation tip + the short English target phrase clearly quoted + one clear task), 3-5 clear sentences when teaching a new phrase/rule (1-2 for quick feedback), warm and never lazy or vague. Keep reply_pt in Portuguese: do not switch sentences or conversation to English inside it; only quote the short English target expression when teaching it.",
            "Teaching: when the student wants to say something (they wrote in Portuguese) or a useful chunk fits, teach how to say it in English: phrase_en = {\"en\": a natural English sentence, \"pt\": its Portuguese meaning}; mention ONLY the short target expression inside reply_pt (quoted) and invite the student to repeat it aloud in Portuguese (repita comigo / tente repetir), without adding a separate English sentence at the end.",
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
        tipo_aula = lesson_engine.normalize_lesson_type(lesson_type)
        if resuming:
            alvo_retomada = (
                f" Keep or reinforce the active target {json.dumps(active_target_en)} in phrase_en and target_en and ask the student to repeat it aloud."
                if active_target_en
                else " Propose a fresh, concrete phrase or rule challenge in phrase_en and target_en and ask the student to repeat or answer aloud."
            )
            linhas.append(
                f"This is a VOICE RESUME of an ongoing {tipo_aula} lesson: YOU take charge immediately as the teacher. "
                "Greet the student in 1 brief natural sentence (never use robotic canned text), do NOT ask what they want to talk about, "
                "and immediately continue the lesson." + alvo_retomada
            )
        else:
            linhas.append(
                f"This is the opening turn of a {tipo_aula} lesson: YOU take charge immediately. "
                "Do NOT ask 'what do you want to learn today?', and do NOT start by just ordering the student to repeat a phrase cold. "
                "First contextualize the topic in Brazilian Portuguese, explain clearly what each key word or expression means (word-by-word / chunk-by-chunk), and ONLY at the end present the phrase in phrase_en and target_en for the student to repeat."
            )
        if tipo_aula == "repeticao":
            drills = lesson_engine.PRONUNCIATION_DRILLS_BY_LEVEL.get(nivel) or lesson_engine.PRONUNCIATION_DRILLS_BY_LEVEL["A1"]
            ex_en, ex_pt = drills[0]
            linhas.append(
                f"PRONUNCIATION DRILL FOCUS: pick an essential phrase for {nivel} (e.g. '{ex_en}' — {ex_pt}). First explain in PT-BR when it is used, what each word means, and give 1 pronunciation tip; then put it in phrase_en and target_en and ask the student to repeat it aloud."
            )
        elif tipo_aula == "gramatica":
            topics_gram = lesson_engine.GRAMMAR_TOPICS_BY_LEVEL.get(nivel) or lesson_engine.GRAMMAR_TOPICS_BY_LEVEL["A1"]
            chosen_gram = topic if topic else topics_gram[0]
            linhas.append(
                f"GRAMMAR RULE FOCUS: teach the rule '{chosen_gram}' in 3-4 clear sentences in PT-BR explaining how it works and what each part means, with 1 practical English example in phrase_en and target_en, then ask the student to repeat or form a sentence aloud."
            )
        elif modo_conv == "aprender" and not force_pt:
            if explicit_lesson_type:
                linhas.append(
                    "Opening in aprender mode: greet briefly in Portuguese in reply_pt, contextualize the topic in 1 sentence, explain the meaning of each key word/chunk of the first English phrase in Portuguese, and at the end put it in phrase_en and target_en asking the student to repeat aloud. Do NOT open with an English-only demand."
                )
            else:
                linhas.append(
                    "Opening in aprender mode: greet warmly in Portuguese in reply_pt and IMMEDIATELY start teaching a concrete, useful English phrase at the student's level (from the unit/topic if available, otherwise a practical everyday phrase). NEVER reply only with a vague question; NEVER stop at asking \"O que você quer aprender ou dizer em inglês?\" — instead greet and teach. Contextualize it in 1 sentence, explain the key words in PT-BR, give 1 pronunciation tip, write the English phrase inside reply_pt, and put the SAME phrase in phrase_en and target_en asking the student to repeat it aloud. Do NOT open with an English-only demand."
                )
        elif modo_conv == "praticar":
            linhas.append(
                "Opening in praticar mode: greet briefly in English in reply_en, model the first target phrase in phrase_en and target_en, and ask the student to say or answer it."
            )
        elif modo_conv == "imersao" and not force_pt:
            linhas.append(
                "Opening in imersao mode: greet in English in reply_en, set the first English challenge in target_en, and ask the student to speak."
            )
    if lesson_type:
        tipo_norm = lesson_engine.normalize_lesson_type(lesson_type)
        linhas.append(
            f"LESSON ENGINE STATE: lesson_type='{tipo_norm}', stage='{lesson_stage or 'drill_repeat'}', "
            f"active_target_en={json.dumps(active_target_en) if active_target_en else 'null'}, "
            f"attempts_on_target={int(attempts_on_target or 0)}."
        )
        if tipo_norm == "repeticao" and not opening:
            drills = lesson_engine.PRONUNCIATION_DRILLS_BY_LEVEL.get(nivel) or lesson_engine.PRONUNCIATION_DRILLS_BY_LEVEL["A1"]
            sample_list = "; ".join(f"{en} ({pt})" for en, pt in drills[:3])
            linhas.append(f"Suggested pronunciation drills for {nivel}: {sample_list}.")
        elif tipo_norm == "gramatica" and not opening:
            topics_gram = lesson_engine.GRAMMAR_TOPICS_BY_LEVEL.get(nivel) or lesson_engine.GRAMMAR_TOPICS_BY_LEVEL["A1"]
            linhas.append("Grammar curriculum topics for this level: " + "; ".join(topics_gram[:3]) + ".")
    if must_insist and active_target_en:
        missing = (drill_eval or {}).get("missing_words") or []
        spoken = (drill_eval or {}).get("spoken") or ""
        sim = (drill_eval or {}).get("similarity")
        hint_skip = (
            " Also briefly remind them at the end that they can say 'pode passar' if they want to skip this phrase."
            if int(attempts_on_target or 0) >= 2
            else ""
        )
        linhas.append(
            f"MANDATORY TEACHER INSISTENCE RULE: The student has NOT passed the active target '{active_target_en}' "
            f"(student said: {json.dumps(spoken, ensure_ascii=False)}; missing_words={missing}; similarity={sim}). "
            "The transcript comes from speech recognition and may be imperfect: if similarity is low (below 0.65), do NOT claim the student said X as a fact — say you did not understand it well and ask them to repeat slowly. "
            "DO NOT move on, DO NOT change the topic, and DO NOT praise as correct. "
            "TEACH LIKE A REAL PHONETICS & SPELLING COACH (never just repeat 'quase, repita'): "
            "identify the exact sound or word that came out wrong (for instance, if they said 'eit' instead of 'eight', explain that in English 'gh' in 'eight' is silent, 'ei' sounds like 'êi', and they must finish with a light /t/ by touching the tip of the tongue right behind the upper front teeth). "
            "Give a concrete tip on tongue/lips placement or spelling rule in Brazilian Portuguese, model "
            f"'{active_target_en}' again in phrase_en and keep target_en EXACTLY '{active_target_en}', and ask them to repeat calmly (letting them know you slowed down the English audio to help). "
            "KEEP IT SHORT: at most 4 short sentences. Give ONE concrete tip, only for the missing/mismatched word, and never repeat a tip already given in this conversation. "
            f"NEVER start with 'Você disse' and NEVER quote the transcript when similarity < 0.65: say you did not understand it well instead. Always end with 'Repita: {active_target_en}'.{hint_skip}"
        )
    if speed_request is not None:
        try:
            spd = float(speed_request)
        except (TypeError, ValueError):
            spd = 0.75
        alvo = (
            f" Use the active target '{active_target_en}' as the slow model phrase."
            if active_target_en
            else " Pick a short useful phrase already being taught (phrase_en) as the slow model phrase."
        )
        linhas.append(
            f"STUDENT ASKED TO CHANGE SPEAKING SPEED (requested speed={spd:.2f}): "
            "Acknowledge naturally in 1 short sentence in the main reply language, without "
            "starting a new topic and without marking the student as wrong. The audio will "
            "play slower for BOTH languages now." + alvo +
            " Repeat the phrase slowly and keep phrase_en.en and target_en EXACTLY identical."
        )
    if isinstance(speech_metrics, dict) and speech_metrics:
        dur = speech_metrics.get("active_sec") or speech_metrics.get("duration_sec")
        wps = speech_metrics.get("words_per_sec")
        pace = speech_metrics.get("pace") or "steady"
        wc = speech_metrics.get("word_count")
        linhas.append(
            f"SPEECH ACOUSTICS & DELIVERY DATA: active_speech_duration={dur}s, word_count={wc}, "
            f"rate={wps} words/sec, pace='{pace}'. Use this as a real teacher, in at most ONE short sentence: "
            "the comfortable target for a learner repeating a phrase is 1.2-2.2 words/sec. "
            "if pace='fast' (or rate above 2.5), say they rushed and may be swallowing final sounds, and give a concrete slower target; "
            "if pace='slow', encourage careful articulation or connecting words smoothly; "
            "if pace='steady', reinforce their good rhythm. Never repeat the numbers mechanically."
        )
    elif student_skipped:
        linhas.append(
            "STUDENT REQUESTED SKIP: The student explicitly said to move on ('pode passar' / skip). "
            "Acknowledge calmly in 1 short sentence without scolding, then introduce the next phrase/word by contextualizing it and explaining in Brazilian Portuguese what each key word means before setting the new target_en and phrase_en."
        )
    elif drill_eval and drill_eval.get("passed"):
        linhas.append(
            f"DRILL PASSED: The student accurately produced '{active_target_en}'. "
            "Praise in ONE short sentence in Brazilian Portuguese WITHOUT quoting the old English phrase again, then TEACH the next phrase before asking for repetition: contextualize when it is used, explain in Brazilian Portuguese what each key word means, give a pronunciation tip and one short example; only then set the new target_en and phrase_en (identical text) and ask the student to repeat it. Never just announce the next phrase without teaching it. If the only difference was a number as a digit instead of a word (6 vs six), treat it as PERFECT and do not mention numbers at all."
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
        "(original, corrected) and explain the mistake and the English rule behind it "
        "in Brazilian Portuguese in explanation_pt using 2-4 clear, practical sentences "
        "(give a concrete example when helpful). explanation_pt is ALWAYS in Brazilian "
        "Portuguese, in every mode. If there is no mistake, correction must be null.",
        "repeat_en: when (and only when) you corrected something, put a short "
        "phrase in English for the student to listen and repeat; otherwise null.",
        "target_en: the exact English word or short sentence you want the student to "
        "say or repeat aloud right now (null only in recap or pure closing). Whenever "
        "phrase_en is non-null, target_en MUST be the exact same English text as phrase_en.en.",
        "lesson_stage: one of \"explain\", \"drill_repeat\", \"practice\", \"recap\".",
        "phrase_en: {\"en\": natural English sentence, \"pt\": Portuguese meaning} "
        "whenever teaching, modeling, or asking the student to repeat a phrase; otherwise null. "
        "In aprender mode quote only the short English target inside reply_pt, keeping the rest in Portuguese; "
        "in praticar/imersao write the phrase inside reply_en. Never mix long English sentences into reply_pt. "
        "Never use different English texts in phrase_en.en and target_en.",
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
        '"target_en": string|null, '
        '"lesson_stage": "explain"|"drill_repeat"|"practice"|"recap", '
        '"new_vocab": [{"en": string, "pt": string, "example_en": string}], '
        '"level_suggestion": "A1".."C1", '
        '"mood": "happy"|"neutral"|"love"|"sad", '
        '"gesture": "thumbup"|"ok"|"handup"|"shrug"|"index"|"side"|null, "gesture_map": [{"trecho": string, "gesture": "thumbup"|"ok"|"handup"|"shrug"|"index"|"side"}], '
        '"voice_style": "neutral"|"warm"|"encouraging"|"excited"|"curious"|'
        '"gentle"|"calm"|"playful", '
        '"voice_direction": string|null, '
        '"voice_tags": {"boson": [{"trecho": string, "tag": string}], '
        '"elevenlabs": [{"trecho": string, "tag": string}]}, '
        '"speech_speed": number|null}',
        "new_vocab: 0-3 useful words from this conversation (en, pt translation, "
        "example_en sentence in English). Empty list if none.",
        "mood: choose the natural facial emotion for your reply (happy when welcoming/praising/chatting warmly, neutral when explaining, love when celebrating great effort, sad when empathizing); gesture: prefer a real hand gesture over null on teaching turns (handup for greeting, thumbup for praise, ok when confirming, shrug when uncertain, index when explaining a tip, side when presenting an example). Use null only when no gesture fits. gesture_map: optional list (max 3) telling WHERE to gesture DURING the spoken reply: copy an EXACT excerpt from reply_en or reply_pt and choose one of the six gestures; it makes the avatar gesture with the words instead of only at the start; [] when nothing applies.",
        "voice_style: choose vocal delivery for text-to-speech: neutral for calm info, warm for friendly welcome, encouraging for praise/effort, excited for big wins or enthusiasm, curious for a question, gentle for correction/comfort, calm for slow explanation, playful for a light joke. This is meta-data only: never speak or write style tags, SSML, audio tags or ALL CAPS in reply_en/reply_pt. For emphasis in speech use natural punctuation (comma, period, ellipsis …), short phrases and quotation marks around the target English phrase.",
        "FINAL TONE CHECK: every reply_pt must sound like the witty, debauched Brazilian friend teacher described at the top, including corrections and 'did not understand' turns. Zero profanity, and the joke always targets the English, never the person.",
        "voice_direction: optional rich ElevenLabs audio direction for speech delivery: choose 1-3 natural-language cues (NO brackets), separated by ' | ', in chronological order across your reply and matching its tone and energy. Examples: 'Quiet, measured narration', 'Pause, dry amusement', 'Gradually building energy', 'Warm, friendly teacher, conversational pace', 'Playful, light, with dry amusement', 'Quick, light, playful pace', 'Softly, with wonder', 'Building tension, measured pace', 'Gentle, reassuring and patient'. Use it together with voice_style; this is meta-data only: never speak, write or mention the cues, brackets, audio tags or SSML in reply_en/reply_pt, and never use ALL CAPS for emphasis.",
        "voice_tags: optional position-aware delivery. When the student asks you to speak slower/faster, to pause, or to emphasize a specific part, keep speech_speed null and mark the EXACT excerpt (copied verbatim from reply_en or reply_pt) with the tag of each provider: Boson/Higgs accepts ONLY <|prosody:speed_very_slow|>, <|prosody:speed_slow|>, <|prosody:speed_fast|>, <|prosody:speed_very_fast|>, <|prosody:pause|>, <|prosody:long_pause|>, <|prosody:expressive_high|>, <|prosody:expressive_low|>, <|prosody:pitch_low|>, <|prosody:pitch_high|>; ElevenLabs v3/v4 AND Fish Audio (OpenRouter) accept a short bracketed English cue at the start of the sentence, e.g. [slowly], [very slow], [fast], [pause], [whispers], [excited], [calm], [sad]; for Fish Audio put these cues under the \"elevenlabs\" key. Max 3 for Boson and ElevenLabs; Fish Audio may use up to 6 cues, and for Fish each cue is inserted right before its exact excerpt (not necessarily at the sentence start). {} when nothing applies. Never write tags inside reply_en/reply_pt.",
        "speech_speed: ALWAYS null. Never slow or speed up the voice with numbers; the delivery is controlled by voice_tags at the exact position (the TTS provider applies the tag). If the student asks for slower/faster speech, acknowledge it naturally and mark the target excerpt with voice_tags.",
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
    estilo = d.get("tutor_style") if d.get("tutor_style") in ("acolhedora", "direta", "dinamica", "professora") else "acolhedora"
    apoio = bool(d.get("pt_support")) if d.get("pt_support") is not None else True
    return estilo, apoio, modo_conversa_valido(d.get("conversation_mode"))


def _extract_meta_historico(row) -> tuple[str, dict]:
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
    return texto_en, meta


def _texto_historico_tutora(row) -> str:
    """Texto da tutora no historico p/ o LLM: o reply PRINCIPAL guardado.

    R6: turnos aprender/override guardam reply_pt+main_lang embutidos
    (correction_json quando ha correcao; metadados JSON em
    text_pt_explicacao quando nao ha). Sem metadados (turno legado),
    vale text_en como antes."""
    texto_en, meta = _extract_meta_historico(row)
    if meta.get("main_lang") == "pt" and isinstance(meta.get("reply_pt"), str) and meta["reply_pt"].strip():
        return meta["reply_pt"].strip()
    return texto_en


def _assistant_history_json(row) -> str:
    """Serializa o turno anterior do assistant como JSON compacto p/ o LLM."""
    texto_en, meta = _extract_meta_historico(row)
    reply_pt = meta.get("reply_pt") if isinstance(meta.get("reply_pt"), str) else None
    if meta.get("main_lang") == "pt" or (reply_pt and reply_pt.strip()):
        obj: dict = {
            "reply_pt": (reply_pt or texto_en).strip(),
            "reply_en": None,
        }
        phrase = meta.get("phrase_en")
        if isinstance(phrase, dict) and phrase.get("en"):
            obj["phrase_en"] = phrase
        return json.dumps(obj, ensure_ascii=False)
    return json.dumps(
        {"reply_en": texto_en, "reply_pt": None},
        ensure_ascii=False,
    )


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
    lesson_type: str | None = None
    speech_metrics: dict | None = None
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
    lesson_ctx=None,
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
    lctx = lesson_ctx or {}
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
                lesson_type=lctx.get("lesson_type"),
                lesson_stage=lctx.get("stage"),
                active_target_en=lctx.get("active_target_en"),
                drill_eval=lctx.get("drill_result"),
                must_insist=bool(lctx.get("must_insist")),
                student_skipped=bool(lctx.get("student_skipped")),
                attempts_on_target=int(lctx.get("attempts_on_target") or 0),
                explicit_lesson_type=bool(lctx.get("explicit_lesson_type")),
                resuming=bool(lctx.get("resuming")),
                speech_metrics=lctx.get("speech_metrics"),
                speed_request=lctx.get("speed_request"),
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
                {"role": "assistant", "content": _assistant_history_json(row)}
            )
    if opening:
        if lctx.get("resuming"):
            messages.append(
                {
                    "role": "user",
                    "content": (
                        "[Resume the voice lesson now. Greet briefly and immediately "
                        "lead the next step or repeat target as the teacher.]"
                    ),
                }
            )
        else:
            # Abertura R3: instrucao sintetica no lugar da fala do aluno —
            # a tutora gera a primeira mensagem (nada do aluno e salvo).
            partes = ["[Start the lesson now."]
            if lctx.get("lesson_type"):
                partes.append(f"Lesson type: {lctx['lesson_type']}.")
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
        # O que o LLM VÊ não pode acusar um erro que não existe: se o
        # drill passou e a única diferença era número em dígito vs
        # palavra ("6" vs "six"), ele recebe o próprio alvo. A mensagem
        # salva/exibida continua a fala original do aluno.
        conteudo_aluno = message_en
        alvo_drill = (lesson_ctx or {}).get("active_target_en")
        drill_result = (lesson_ctx or {}).get("drill_result") or {}
        if (
            alvo_drill
            and drill_result.get("passed")
            and lesson_engine.mesma_fala_normalizada(message_en, alvo_drill)
        ):
            conteudo_aluno = alvo_drill
        messages.append({"role": "user", "content": conteudo_aluno})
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
    if (
        payload.lesson_type is not None
        and payload.lesson_type not in lesson_engine.LESSON_TYPES
    ):
        raise HTTPException(
            status_code=422,
            detail=(
                "Tipo de aula não reconhecido. Escolha um de: "
                + ", ".join(lesson_engine.LESSON_TYPES)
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
        if not (
            payload.topic
            or payload.scenario
            or payload.lesson_unit_id
            or payload.lesson_type
            or payload.session_id is not None
        ):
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
    lesson_ctx = lesson_engine.prepare_turn_context(
        user_id,
        session_id,
        payload.message_en,
        opening=payload.opening,
        requested_lesson_type=payload.lesson_type,
    )
    lesson_ctx["explicit_lesson_type"] = payload.lesson_type is not None
    if isinstance(payload.speech_metrics, dict) and payload.speech_metrics:
        sm = {}
        for k in ("duration_sec", "active_sec", "word_count", "words_per_sec"):
            v = payload.speech_metrics.get(k)
            if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v)):
                sm[k] = round(float(v), 2)
        pace = payload.speech_metrics.get("pace")
        if isinstance(pace, str) and pace in ("fast", "slow", "steady"):
            sm["pace"] = pace
        if sm:
            lesson_ctx["speech_metrics"] = sm
    if (
        unit is None
        and lesson_ctx["lesson_type"] == "aula"
        and not payload.scenario
        and not payload.topic
    ):
        unit = lesson_engine.pick_active_unit(
            user_id, _user_nivel(user_id), UNITS_BY_LEVEL
        )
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
        lesson_ctx=lesson_ctx,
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
            # Titulo da abertura: cenario > tema > unidade > tipo de aula.
            if payload.scenario:
                titulo = SCENARIOS[payload.scenario]["titulo_pt"]
            elif payload.topic:
                titulo = payload.topic
            elif unit is not None:
                titulo = unit["titulo"]
            elif payload.lesson_type:
                titulo = lesson_engine.LESSON_TITLES_PT.get(
                    payload.lesson_type, "Aula com a Mia"
                )
            else:
                titulo = "Nova conversa"
            session = db.create_session(user_id, titulo[:40])
        else:
            session = db.create_session(user_id, payload.message_en[:40])
        session_id = session["id"]

    # Fonte unica da frase: phrase_en.en e target_en NUNCA podem divergir.
    # Em insistencia, o alvo ativo manda (inclusive sobre phrase_en).
    phrase_en = result.get("phrase_en")
    if lesson_ctx.get("must_insist") and lesson_ctx.get("active_target_en"):
        active_target = str(lesson_ctx.get("active_target_en")).strip()
        active_pt = str(lesson_ctx.get("active_target_pt") or "").strip()
        same_en = (
            isinstance(phrase_en, dict)
            and (phrase_en.get("en") or "").strip().casefold()
            == active_target.casefold()
        )
        if not same_en:
            pt = ""
            if isinstance(phrase_en, dict):
                pt = str(phrase_en.get("pt") or "").strip()
            phrase_en = {"en": active_target, "pt": active_pt or pt}
        result["phrase_en"] = phrase_en
        result["target_en"] = active_target
    elif isinstance(phrase_en, dict) and phrase_en.get("en"):
        result["target_en"] = str(phrase_en["en"]).strip()

    next_state = lesson_engine.compute_next_state(lesson_ctx, result)
    lesson_engine.save_lesson_state(user_id, session_id, next_state)
    final_target_en = next_state.get("target_en")
    if (
        isinstance(phrase_en, dict)
        and final_target_en
        and str(phrase_en.get("en") or "").strip().casefold()
        != str(final_target_en).strip().casefold()
    ):
        phrase_en = {
            "en": final_target_en,
            "pt": phrase_en.get("pt") or next_state.get("target_pt") or "",
        }
    if lesson_ctx.get("must_insist") and final_target_en and not phrase_en:
        phrase_en = {
            "en": final_target_en,
            "pt": next_state.get("target_pt") or "",
        }

    # Velocidade: pedido explicito (ou speech_speed do LLM) vale para os
    # DOIS idiomas; erro/insistencia desacelera o modelo; alvo padrao fala
    # devagar; e o PT tambem tem piso lento para iniciantes.
    req_speed = None if payload.opening else lesson_ctx.get("speed_request")
    if req_speed is None and not payload.opening:
        req_speed = lesson_engine.detect_speed_request(payload.message_en)
    requested_speech_speed = None
    if req_speed is not None:
        en_speech_speed = req_speed
        pt_speech_speed = req_speed
        requested_speech_speed = req_speed
    elif lesson_ctx.get("must_insist"):
        # A correcao NAO forca lentidao: quem controla o ritmo e o aluno
        # (pedido explicito) ou o botao de velocidade.
        en_speech_speed = None
        pt_speech_speed = None
    elif final_target_en:
        en_speech_speed = None
        pt_speech_speed = None
    else:
        en_speech_speed = None
        pt_speech_speed = None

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
        "mood": result.get("mood"),
        "gesture": result.get("gesture"),
        "gesture_map": result.get("gesture_map") or [],
        "voice_style": result.get("voice_style"),
        "voice_direction": result.get("voice_direction"),
        "voice_tags": result.get("voice_tags") or {},
        "speech_speed": result.get("speech_speed"),
        "en_speech_speed": en_speech_speed,
        "pt_speech_speed": pt_speech_speed,
        "requested_speech_speed": requested_speech_speed,
        "lesson_type": next_state["lesson_type"],
        "lesson_stage": next_state["stage"],
        "lesson_stage_label": lesson_engine.STAGE_LABELS_PT.get(
            next_state["stage"]
        ),
        "target_en": final_target_en,
        "drill_result": lesson_ctx.get("drill_result"),
        "must_insist": bool(lesson_ctx.get("must_insist")),
        "attempts_on_target": int(next_state.get("attempts_on_target") or 0),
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
