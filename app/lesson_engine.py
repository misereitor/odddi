"""Motor pedagogico deterministico para a Professora Mia.

Gerencia o ciclo de micro-aula (explicacao -> repeticao -> pratica -> resumo),
a avaliacao objetiva das falas transcritas contra o alvo em ingles (`target_en`)
e a regra de insistencia: a Mia so avanca quando o aluno acerta o alvo ou
pede explicitamente para passar/pular.
"""

from __future__ import annotations

import difflib
import re
import sqlite3
import unicodedata

from app import db

LESSON_TYPES = ("aula", "repeticao", "gramatica", "simulacao")
DEFAULT_LESSON_TYPE = "aula"

LESSON_STAGES = ("explain", "drill_repeat", "practice", "recap")

STAGE_LABELS_PT = {
    "explain": "📘 Explicação",
    "drill_repeat": "🗣️ Repita em voz alta",
    "practice": "🎯 Sua vez de falar",
    "recap": "✅ Resumo da aula",
}

LESSON_TITLES_PT = {
    "aula": "Aula guiada",
    "repeticao": "Treino de fala e repetição",
    "gramatica": "Regra de inglês",
    "simulacao": "Situação real",
}

PRONUNCIATION_DRILLS_BY_LEVEL = {
    "A1": [
        ("Thank you very much.", "Muito obrigado(a). — foco no 'th' sem som de 't'."),
        ("I'm fine, and you?", "Estou bem, e você? — foco na contração 'I'm' e ligação 'and you'."),
        ("I would like some water, please.", "Eu gostaria de um pouco de água, por favor."),
        ("Where is the bathroom?", "Onde fica o banheiro? — foco em 'where' e 'th'."),
    ],
    "A2": [
        ("I usually wake up early on Mondays.", "Eu geralmente acordo cedo às segundas."),
        ("Yesterday I worked from home.", "Ontem eu trabalhei de casa. — foco no '-ed' de 'worked'."),
        ("Could you speak a little slower, please?", "Você poderia falar um pouco mais devagar, por favor?"),
    ],
    "B1": [
        ("I've been thinking about changing my routine.", "Tenho pensado em mudar minha rotina."),
        ("Although it was raining, we decided to walk.", "Embora estivesse chovendo, decidimos caminhar."),
    ],
    "B2": [
        ("I would appreciate it if you could clarify that.", "Eu agradeceria se você pudesse esclarecer isso."),
        ("Regardless of the outcome, we learned a lot.", "Independentemente do resultado, aprendemos muito."),
    ],
    "C1": [
        ("Had I known earlier, I would have handled it differently.", "Se eu soubesse antes, teria lidado de outra forma."),
        ("That nuance completely alters the implication of the statement.", "Essa nuance altera completamente a implicação da fala."),
    ],
}

GRAMMAR_TOPICS_BY_LEVEL = {
    "A1": [
        "Verb to be (am / is / are) com contrações I'm, you're, he's",
        "Perguntas simples com Do / Does no presente",
        "Preposições básicas in / on / at para tempo e lugar",
    ],
    "A2": [
        "Past Simple: verbos regulares (-ed) vs irregulares (went, saw, did)",
        "Will vs Going to para planos e decisões na hora",
        "Much vs Many e There is / There are",
    ],
    "B1": [
        "Present Perfect (have/has + particípio) vs Past Simple",
        "Modais de polidez e obrigação (would, could, should, must, have to)",
        "First & Second Conditional (If I go vs If I went)",
    ],
    "B2": [
        "Passive Voice e foco na ação",
        "Phrasal verbs essenciais no trabalho e no dia a dia",
        "Reported Speech e conectores de contraste (although, despite, however)",
    ],
    "C1": [
        "Inversão enfática e Third/Mixed Conditionals",
        "Nuances de registro formal vs idiomático",
    ],
}

_CONTRACTIONS = {
    "i'm": "i am",
    "you're": "you are",
    "he's": "he is",
    "she's": "she is",
    "it's": "it is",
    "we're": "we are",
    "they're": "they are",
    "that's": "that is",
    "what's": "what is",
    "where's": "where is",
    "who's": "who is",
    "don't": "do not",
    "doesn't": "does not",
    "didn't": "did not",
    "isn't": "is not",
    "aren't": "are not",
    "wasn't": "was not",
    "weren't": "were not",
    "can't": "cannot",
    "couldn't": "could not",
    "won't": "will not",
    "wouldn't": "would not",
    "shouldn't": "should not",
    "i'd": "i would",
    "you'd": "you would",
    "i've": "i have",
    "you've": "you have",
    "we've": "we have",
    "they've": "they have",
    "i'll": "i will",
    "you'll": "you will",
    "we'll": "we will",
    "they'll": "they will",
    "let's": "let us",
    "there's": "there is",
}

_SKIP_MULTIWORD_PHRASES = (
    "pode passar",
    "pode pular",
    "proxima frase",
    "proximo exercicio",
    "proxima palavra",
    "vamos pro proximo",
    "vamos para o proximo",
    "vamos continuar",
    "pode continuar",
    "muda de assunto",
    "troca de frase",
    "trocar de frase",
    "move on",
    "let us move on",
    "next one",
    "skip this",
)

_SKIP_EXACT_COMMANDS = {
    "passa",
    "passar",
    "pula",
    "pular",
    "proximo",
    "proxima",
    "segue",
    "seguir",
    "avanca",
    "avancar",
    "skip",
    "next",
}

_SKIP_PREFIX_RE = re.compile(
    r"^(?:por favor\s+)?(?:pode\s+|quero\s+|vamos\s+)?(?:passa|passar|pula|pular|skip|next|avanca|avancar|segue|seguir|proximo|proxima)(?:\s+(?:essa|esse|isso|por favor|please))?$"
)


def normalize_lesson_type(value) -> str:
    if isinstance(value, str):
        norm = value.strip().lower()
        if norm in LESSON_TYPES:
            return norm
    return DEFAULT_LESSON_TYPE


def _strip_accents_lower(text: str) -> str:
    nfd = unicodedata.normalize("NFD", str(text or "").lower())
    return "".join(ch for ch in nfd if unicodedata.category(ch) != "Mn")


def _normalize_for_match(text: str) -> str:
    clean = _strip_accents_lower(text)
    clean = clean.replace("’", "'").replace("‘", "'")
    tokens = []
    for raw_tok in re.findall(r"[a-z0-9']+", clean):
        expanded = _CONTRACTIONS.get(raw_tok, raw_tok)
        tokens.extend(expanded.split())
    return " ".join(tokens)


# Palavras de hesitacao que NAO contam na avaliacao do drill. Elas ficam na
# transcricao (o STT e literal), mas nao podem reprovar quem so gaguejou.
_FILLERS_AVALIACAO = {"uh", "um", "ah", "eh", "hmm", "mmm", "er", "err", "oh"}
_NUMEROS_PALAVRA = {
    "zero": "0", "one": "1", "two": "2", "three": "3", "four": "4",
    "five": "5", "six": "6", "seven": "7", "eight": "8", "nine": "9",
    "ten": "10", "eleven": "11", "twelve": "12", "thirteen": "13",
    "fourteen": "14", "fifteen": "15", "sixteen": "16", "seventeen": "17",
    "eighteen": "18", "nineteen": "19", "twenty": "20", "thirty": "30",
    "forty": "40", "fifty": "50", "sixty": "60", "seventy": "70",
    "eighty": "80", "ninety": "90", "hundred": "100",
}


def _tokens_para_avaliacao(texto: str) -> list[str]:
    """Tokens do STT sem hesitacao e sem repeticao imediata (gagueira)."""
    limpos: list[str] = []
    for palavra in _normalize_for_match(texto).split():
        if palavra in _FILLERS_AVALIACAO:
            continue
        # O STT pode devolver o número em dígito ou por extenso.
        palavra = _NUMEROS_PALAVRA.get(palavra, palavra)
        if limpos and palavra == limpos[-1]:
            continue
        limpos.append(palavra)
    return limpos


def mesma_fala_normalizada(a: str, b: str) -> bool:
    """True quando dois textos só diferem na forma (ex.: '6' vs 'six')."""
    return _tokens_para_avaliacao(a or "") == _tokens_para_avaliacao(b or "")


def pediu_passar(texto: str) -> bool:
    """True apenas quando o aluno pede explicitamente para passar/pular."""
    if not isinstance(texto, str) or not texto.strip():
        return False
    norm = _normalize_for_match(texto)
    if not norm:
        return False
    if norm in _SKIP_EXACT_COMMANDS or _SKIP_PREFIX_RE.match(norm):
        return True
    return any(phrase in norm for phrase in _SKIP_MULTIWORD_PHRASES)


def detect_speed_request(texto: str) -> float | None:
    """Detecta pedido explicito do aluno para falar mais devagar ou normal."""
    if not isinstance(texto, str) or not texto.strip():
        return None
    norm = _strip_accents_lower(texto)
    if any(
        p in norm
        for p in (
            "bem devagar",
            "muito devagar",
            "super devagar",
            "devagarzinho",
            "very slowly",
            "bem lento",
            "muito lento",
        )
    ):
        return 0.68
    if any(
        p in norm
        for p in (
            "mais devagar",
            "um pouco mais devagar",
            "fala devagar",
            "fale devagar",
            "falar devagar",
            "devagar",
            "mais lento",
            "mais lentamente",
            "fala mais lento",
            "fale mais lento",
            "pausadamente",
            "speak slower",
            "speak more slowly",
            "more slowly",
            "a little slower",
            "slower",
            "slowly",
            "slow down",
        )
    ):
        return 0.75
    if any(
        p in norm
        for p in (
            "velocidade normal",
            "falar normal",
            "fala normal",
            "normal speed",
            "mais rapido",
            "mais rapidamente",
            "speak faster",
            "faster",
        )
    ):
        return 1.0
    return None


def evaluate_drill(target_en: str, spoken_text: str) -> dict:
    """Compara de forma deterministica o que o aluno disse contra `target_en`.

    A transcricao do STT e LITERAL (mantem gagueira, hesitacao e erros), mas a
    AVALIACAO precisa ser justa com ruido de fala/STT: hesitacoes e repeticoes
    imediatas sao ignoradas e uma palavra quase igual (letra engolida) conta
    como a palavra-alvo. O `spoken` devolvido continua sendo o texto original.
    """
    target_words = _tokens_para_avaliacao(target_en)
    spoken_words = _tokens_para_avaliacao(spoken_text)
    # A similaridade compara as MESMAS formas canônicas do matching
    # (ex.: "six" e "6" já viraram "6").
    norm_target = " ".join(target_words)
    norm_spoken = " ".join(spoken_words)

    if not target_words:
        return {
            "target_en": target_en,
            "spoken": spoken_text,
            "passed": True,
            "similarity": 1.0,
            "missing_words": [],
            "extra_words": [],
            "status": "passed",
            "skipped": False,
        }

    similarity = difflib.SequenceMatcher(None, norm_target, norm_spoken).ratio()

    spoken_pool = list(spoken_words)
    missing_words = []
    matched_count = 0
    for tw in target_words:
        if tw in spoken_pool:
            spoken_pool.remove(tw)
            matched_count += 1
            continue
        # Letra engolida / erro pequeno do STT: aceita a palavra mais parecida.
        if len(tw) >= 4:
            melhor = None
            melhor_ratio = 0.0
            for cand in spoken_pool:
                if len(cand) < 3:
                    continue
                ratio = difflib.SequenceMatcher(None, tw, cand).ratio()
                if ratio > melhor_ratio:
                    melhor_ratio, melhor = ratio, cand
            if melhor is not None and melhor_ratio >= 0.85:
                spoken_pool.remove(melhor)
                matched_count += 1
                continue
        missing_words.append(tw)

    extra_words = spoken_pool
    coverage = matched_count / len(target_words)

    if len(target_words) <= 3:
        passed = len(missing_words) == 0 and similarity >= 0.85
    else:
        passed = coverage >= 0.85 and similarity >= 0.85

    if passed:
        status = "passed"
    elif similarity >= 0.65 or coverage >= 0.65:
        status = "close"
    else:
        status = "retry"

    return {
        "target_en": target_en,
        "spoken": spoken_text,
        "passed": passed,
        "similarity": round(similarity, 3),
        "missing_words": missing_words,
        "extra_words": extra_words,
        "status": status,
        "skipped": False,
    }


def ensure_lesson_state_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS lesson_session_state (
            session_id INTEGER PRIMARY KEY,
            user_id INTEGER NOT NULL,
            lesson_type TEXT NOT NULL,
            stage TEXT NOT NULL,
            target_en TEXT,
            target_pt TEXT,
            attempts_on_target INTEGER NOT NULL DEFAULT 0,
            turns_in_lesson INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT NOT NULL
        )
        """
    )


def get_lesson_state(user_id: int, session_id: int | None) -> dict | None:
    if session_id is None:
        return None
    try:
        with db.get_connection() as conn:
            ensure_lesson_state_table(conn)
            row = conn.execute(
                "SELECT session_id, user_id, lesson_type, stage, target_en,"
                " target_pt, attempts_on_target, turns_in_lesson, updated_at"
                " FROM lesson_session_state"
                " WHERE session_id = ? AND user_id = ?",
                (int(session_id), int(user_id)),
            ).fetchone()
    except sqlite3.Error:
        return None
    if row is None:
        return None
    return dict(row)


def save_lesson_state(user_id: int, session_id: int, state: dict) -> None:
    try:
        with db.get_connection() as conn:
            with conn:
                ensure_lesson_state_table(conn)
                conn.execute(
                    """
                    INSERT INTO lesson_session_state (
                        session_id, user_id, lesson_type, stage,
                        target_en, target_pt, attempts_on_target,
                        turns_in_lesson, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(session_id) DO UPDATE SET
                        lesson_type = excluded.lesson_type,
                        stage = excluded.stage,
                        target_en = excluded.target_en,
                        target_pt = excluded.target_pt,
                        attempts_on_target = excluded.attempts_on_target,
                        turns_in_lesson = excluded.turns_in_lesson,
                        updated_at = excluded.updated_at
                    WHERE lesson_session_state.user_id = excluded.user_id
                    """,
                    (
                        int(session_id),
                        int(user_id),
                        normalize_lesson_type(state.get("lesson_type")),
                        state.get("stage")
                        if state.get("stage") in LESSON_STAGES
                        else "drill_repeat",
                        state.get("target_en"),
                        state.get("target_pt"),
                        int(state.get("attempts_on_target") or 0),
                        int(state.get("turns_in_lesson") or 0),
                        db.utcnow_iso(),
                    ),
                )
    except sqlite3.Error:
        return


def pick_active_unit(user_id: int, nivel: str, units_by_level: dict) -> dict | None:
    units = units_by_level.get(nivel) or []
    if not units:
        return None
    try:
        latest = db.get_latest_attempts_by_unit(user_id, only_legacy=True)
    except Exception:
        return units[0]
    for unit in units:
        attempt = latest.get(unit["id"])
        concluded = (
            attempt is not None
            and int(attempt["total"]) > 0
            and int(attempt["acertos"]) >= int(attempt["total"])
        )
        if not concluded:
            return unit
    return units[0]


def _advance_stage(current_stage: str, turns_in_lesson: int) -> str:
    if current_stage == "explain":
        return "drill_repeat"
    if current_stage == "drill_repeat":
        return "practice"
    if current_stage == "practice":
        return "recap" if (turns_in_lesson + 1) >= 5 else "drill_repeat"
    return "explain"


def prepare_turn_context(
    user_id: int,
    session_id: int | None,
    message_en: str,
    *,
    opening: bool = False,
    requested_lesson_type: str | None = None,
) -> dict:
    """Calcula avaliacao deterministica e regras de insistencia antes do LLM."""
    prev = get_lesson_state(user_id, session_id)
    if requested_lesson_type in LESSON_TYPES:
        lesson_type = requested_lesson_type
    elif prev and prev.get("lesson_type") in LESSON_TYPES:
        lesson_type = prev["lesson_type"]
    else:
        lesson_type = DEFAULT_LESSON_TYPE

    if opening or prev is None:
        if opening and prev is not None:
            prev_stage = (
                prev.get("stage") if prev.get("stage") in LESSON_STAGES else "drill_repeat"
            )
            prev_target = (prev.get("target_en") or "").strip() or None
            prev_target_pt = (prev.get("target_pt") or "").strip() or None
            return {
                "lesson_type": lesson_type,
                "stage": prev_stage,
                "next_stage": prev_stage,
                "active_target_en": prev_target,
                "active_target_pt": prev_target_pt,
                "drill_result": None,
                "must_insist": False,
                "student_skipped": False,
                "resuming": True,
                "attempts_on_target": int(prev.get("attempts_on_target") or 0),
                "turns_in_lesson": int(prev.get("turns_in_lesson") or 0),
            }
        initial_stage = "explain"
        return {
            "lesson_type": lesson_type,
            "stage": initial_stage,
            "next_stage": initial_stage,
            "active_target_en": None,
            "active_target_pt": None,
            "drill_result": None,
            "must_insist": False,
            "student_skipped": False,
            "resuming": False,
            "attempts_on_target": 0,
            "turns_in_lesson": int(prev.get("turns_in_lesson") or 0) if prev else 0,
        }

    prev_stage = (
        prev.get("stage") if prev.get("stage") in LESSON_STAGES else "drill_repeat"
    )
    prev_target = (prev.get("target_en") or "").strip() or None
    prev_target_pt = (prev.get("target_pt") or "").strip() or None
    prev_attempts = int(prev.get("attempts_on_target") or 0)
    turns_in_lesson = int(prev.get("turns_in_lesson") or 0)

    if pediu_passar(message_en):
        next_stage = _advance_stage(prev_stage, turns_in_lesson)
        drill_result = (
            {
                "target_en": prev_target,
                "spoken": message_en,
                "passed": False,
                "similarity": 0.0,
                "missing_words": [],
                "extra_words": [],
                "status": "skipped",
                "skipped": True,
            }
            if prev_target
            else {
                "target_en": None,
                "spoken": message_en,
                "passed": False,
                "similarity": 0.0,
                "missing_words": [],
                "extra_words": [],
                "status": "skipped",
                "skipped": True,
            }
        )
        return {
            "lesson_type": lesson_type,
            "stage": prev_stage,
            "next_stage": next_stage,
            "active_target_en": prev_target,
            "active_target_pt": prev_target_pt,
            "drill_result": drill_result,
            "must_insist": False,
            "student_skipped": True,
            "resuming": False,
            "attempts_on_target": 0,
            "turns_in_lesson": turns_in_lesson,
        }

    speed_request = detect_speed_request(message_en)
    if speed_request is not None:
        # Pedido de velocidade e um comando de controle da aula, nao uma
        # tentativa de repeticao: nao conta como erro nem incrementa tentativas.
        return {
            "lesson_type": lesson_type,
            "stage": prev_stage,
            "next_stage": prev_stage,
            "active_target_en": prev_target,
            "active_target_pt": prev_target_pt,
            "drill_result": None,
            "must_insist": False,
            "student_skipped": False,
            "resuming": False,
            "attempts_on_target": prev_attempts,
            "turns_in_lesson": turns_in_lesson,
            "speed_request": speed_request,
        }

    if prev_target:
        drill_result = evaluate_drill(prev_target, message_en)
        if drill_result["passed"]:
            return {
                "lesson_type": lesson_type,
                "stage": prev_stage,
                "next_stage": _advance_stage(prev_stage, turns_in_lesson),
                "active_target_en": prev_target,
                "active_target_pt": prev_target_pt,
                "drill_result": drill_result,
                "must_insist": False,
                "student_skipped": False,
                "resuming": False,
                "attempts_on_target": 0,
                "turns_in_lesson": turns_in_lesson,
            }
        return {
            "lesson_type": lesson_type,
            "stage": prev_stage,
            "next_stage": prev_stage,
            "active_target_en": prev_target,
            "active_target_pt": prev_target_pt,
            "drill_result": drill_result,
            "must_insist": True,
            "student_skipped": False,
            "resuming": False,
            "attempts_on_target": prev_attempts + 1,
            "turns_in_lesson": turns_in_lesson,
        }

    return {
        "lesson_type": lesson_type,
        "stage": prev_stage,
        "next_stage": _advance_stage(prev_stage, turns_in_lesson),
        "active_target_en": None,
        "active_target_pt": None,
        "drill_result": None,
        "must_insist": False,
        "student_skipped": False,
        "resuming": False,
        "attempts_on_target": 0,
        "turns_in_lesson": turns_in_lesson,
    }


def compute_next_state(prev_ctx: dict, llm_result: dict) -> dict:
    """Resolve o novo estado da aula garantindo o alvo quando `must_insist=True`."""
    turns = int(prev_ctx.get("turns_in_lesson") or 0) + 1
    lesson_type = normalize_lesson_type(prev_ctx.get("lesson_type"))

    if prev_ctx.get("must_insist"):
        return {
            "lesson_type": lesson_type,
            "stage": prev_ctx.get("stage") or "drill_repeat",
            "target_en": prev_ctx.get("active_target_en"),
            "target_pt": prev_ctx.get("active_target_pt"),
            "attempts_on_target": int(prev_ctx.get("attempts_on_target") or 1),
            "turns_in_lesson": turns,
        }
    if prev_ctx.get("speed_request") is not None and prev_ctx.get("active_target_en"):
        return {
            "lesson_type": lesson_type,
            "stage": prev_ctx.get("stage") or "drill_repeat",
            "target_en": prev_ctx.get("active_target_en"),
            "target_pt": prev_ctx.get("active_target_pt"),
            "attempts_on_target": int(prev_ctx.get("attempts_on_target") or 0),
            "turns_in_lesson": turns,
        }

    llm_stage = llm_result.get("lesson_stage")
    next_stage = (
        llm_stage
        if llm_stage in LESSON_STAGES
        else (prev_ctx.get("next_stage") or "drill_repeat")
    )

    raw_target = llm_result.get("target_en")
    target_en = raw_target.strip() if isinstance(raw_target, str) and raw_target.strip() else None
    phrase_en = llm_result.get("phrase_en")
    target_pt = None
    if isinstance(phrase_en, dict):
        if not target_en and isinstance(phrase_en.get("en"), str) and phrase_en["en"].strip():
            target_en = phrase_en["en"].strip()
        if isinstance(phrase_en.get("pt"), str) and phrase_en["pt"].strip():
            target_pt = phrase_en["pt"].strip()

    if next_stage == "recap":
        target_en = None
        target_pt = None

    return {
        "lesson_type": lesson_type,
        "stage": next_stage,
        "target_en": target_en,
        "target_pt": target_pt,
        "attempts_on_target": 0,
        "turns_in_lesson": turns,
    }
