"""Persistencia de aprendizado (Todo 5, plano-exato l.139-147).

Endpoints SOMENTE de leitura/review (o plano nao define POST de
sessao/mensagem neste todo — quem cria conversa/mensagem e o chat do
Todo 4, via helpers de app/db.py + upsert_vocab quando new_vocab vier):

  GET  /api/sessions                  minhas learning_sessions (desc)
  GET  /api/sessions/{id}/messages    mensagens, correction_json parseado
  GET  /api/vocab/due                 vencidas do user (limit 20)
  POST /api/vocab/{id}/review         SM-2 simplificado, grade 0..5
  GET  /api/progress                  nivel/unidades/streak/correcoes/dominio

Regras: todo endpoint exige sessao (get_current_user); user_id vem da
sessao, nunca do payload; recurso de outro usuario -> 404 (nunca 403,
anti-enumeracao). Paths usam `sessions` mesmo com a tabela chamando-se
`learning_sessions` (a tabela `sessions` e a de auth do Todo 3).
"""

import json

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator

from app import db, tts
from app.auth import get_current_user

router = APIRouter(prefix="/api", tags=["learning"])

LEVELS = ("A1", "A2", "B1", "B2", "C1")
GOALS = ("viagem", "trabalho", "estudos", "morar-fora", "hobby", "outro")
FAMILIARITIES = ("nunca_estudei", "um_pouco", "consigo_conversar")
# R3: estilo da tutora — acolhedora ou direta (objetiva, com respeito).
# Nunca uma opcao agressiva.
TUTOR_STYLES = ("acolhedora", "direta")
# R6: modo de conversa persistido por aluno (default aprender).
CONVERSATION_MODES = ("aprender", "praticar", "imersao")
DEFAULT_CONVERSATION_MODE = "aprender"


class ReviewRequest(BaseModel):
    grade: int = Field(ge=0, le=5)


class OnboardingRequest(BaseModel):
    """Tudo opcional (R2): pular a etapa inteira e valido — so grava
    onboarding_done=1. Valores fora dos conjuntos saneados = 422."""

    display_name: str | None = None
    goal: str | None = None
    familiarity: str | None = None
    pt_support: bool | None = None
    tutor_style: str | None = None
    provisional_level: str | None = None
    # R3 (aditivo): vozes escolhidas; validadas contra a allowlist do TTS.
    voice_en: str | None = None
    voice_pt: str | None = None
    # R6 (aditivo): modo de conversa; fora do conjunto = 422.
    conversation_mode: str | None = None

    @field_validator("display_name", "tutor_style", "voice_en", "voice_pt", mode="before")
    @classmethod
    def _trim_texto(cls, v):
        if v is None:
            return None
        texto = str(v).strip()
        return texto[:160] if texto else None

    @field_validator("tutor_style")
    @classmethod
    def _check_tutor_style(cls, v):
        if v is None:
            return None
        if v not in TUTOR_STYLES:
            raise ValueError(
                "tutor_style deve ser 'acolhedora' ou 'direta' "
                "(não há opção agressiva)"
            )
        return v

    @field_validator("voice_en")
    @classmethod
    def _check_voice_en(cls, v):
        if v is None:
            return None
        if v not in tts.VOICE_IDS_EN:
            raise ValueError("voice_en fora da lista de vozes de inglês disponíveis")
        return v

    @field_validator("conversation_mode", mode="before")
    @classmethod
    def _check_conversation_mode(cls, v):
        if v is None or (isinstance(v, str) and not v.strip()):
            return None
        texto = str(v).strip()
        if texto not in CONVERSATION_MODES:
            raise ValueError(
                f"conversation_mode deve ser um de {CONVERSATION_MODES}"
            )
        return texto

    @field_validator("voice_pt")
    @classmethod
    def _check_voice_pt(cls, v):
        if v is None:
            return None
        if v not in tts.VOICE_IDS_PT:
            raise ValueError("voice_pt fora da lista de vozes de português disponíveis")
        return v

    @field_validator("goal", mode="before")
    @classmethod
    def _check_goal(cls, v):
        if v is None or (isinstance(v, str) and not v.strip()):
            return None
        if v not in GOALS:
            raise ValueError(f"goal deve ser um de {GOALS}")
        return v

    @field_validator("familiarity", mode="before")
    @classmethod
    def _check_familiarity(cls, v):
        if v is None or (isinstance(v, str) and not v.strip()):
            return None
        if v not in FAMILIARITIES:
            raise ValueError(f"familiarity deve ser um de {FAMILIARITIES}")
        return v

    @field_validator("provisional_level", mode="before")
    @classmethod
    def _check_provisional(cls, v):
        if v is None or (isinstance(v, str) and not v.strip()):
            return None
        if v not in LEVELS:
            raise ValueError(f"provisional_level deve ser um de {LEVELS}")
        return v


def _prefs_dict(row) -> dict:
    if row is None:
        return {
            "display_name": None,
            "goal": None,
            "familiarity": None,
            "pt_support": True,
            "tutor_style": "acolhedora",
            "onboarding_done": False,
            "voice_en": None,
            "voice_pt": None,
            "conversation_mode": DEFAULT_CONVERSATION_MODE,
        }
    d = dict(row)
    modo = d.get("conversation_mode")
    return {
        "display_name": d.get("display_name"),
        "goal": d.get("goal"),
        "familiarity": d.get("familiarity"),
        "pt_support": bool(d["pt_support"]) if d.get("pt_support") is not None else True,
        "tutor_style": d.get("tutor_style") or "acolhedora",
        "onboarding_done": bool(d.get("onboarding_done")),
        "voice_en": d.get("voice_en"),
        "voice_pt": d.get("voice_pt"),
        "conversation_mode": modo if modo in CONVERSATION_MODES else DEFAULT_CONVERSATION_MODE,
    }


def _profile_dict(user_id: int) -> dict:
    """Perfil R2: nivel NULL de verdade (sem mascara A1) + origem."""
    learning_row = db.get_user_learning(user_id)
    nivel = None
    level_source = None
    placement_taken = False
    if learning_row is not None:
        d = dict(learning_row)
        nivel = d.get("nivel")
        level_source = d.get("level_source")
        placement_taken = bool(d.get("placement_taken_at")) or (
            level_source == "placement"
        )
    return {
        "nivel": nivel,
        "level_source": level_source,
        "placement_taken": placement_taken,
        "prefs": _prefs_dict(db.get_user_prefs(user_id)),
    }


def _message_dict(row) -> dict:
    msg = dict(row)
    raw = msg.get("correction_json")
    if raw is None:
        msg["correction_json"] = None
    else:
        try:
            msg["correction_json"] = json.loads(raw)
        except (TypeError, ValueError):
            msg["correction_json"] = raw
    return msg


def _not_found():
    raise HTTPException(status_code=404, detail="Nao encontrado")


@router.get("/sessions")
def list_sessions(current_user: dict = Depends(get_current_user)):
    return [dict(r) for r in db.list_sessions(current_user["id"])]


@router.get("/sessions/{session_id}/messages")
def list_messages(
    session_id: int,
    current_user: dict = Depends(get_current_user),
):
    try:
        rows = db.list_messages(current_user["id"], session_id)
    except LookupError:
        _not_found()
    return [_message_dict(r) for r in rows]


@router.get("/vocab/due")
def vocab_due(current_user: dict = Depends(get_current_user)):
    return [dict(r) for r in db.get_due_vocab(current_user["id"])]


@router.post("/vocab/{vocab_id}/review")
def vocab_review(
    vocab_id: int,
    payload: ReviewRequest,
    current_user: dict = Depends(get_current_user),
):
    row = db.review_vocab(current_user["id"], vocab_id, payload.grade)
    if row is None:
        _not_found()
    return dict(row)


@router.get("/sessions/{session_id}/summary")
def session_summary(
    session_id: int,
    current_user: dict = Depends(get_current_user),
):
    """R3: resumo derivado SOMENTE das mensagens da sessao.

    turnos = respostas da tutora (assistant); numa conversa normal e
    igual ao numero de mensagens do aluno, e a abertura guiada conta
    como 1 turno. correcoes vem de correction_json (original cai para
    o texto do aluno anterior quando o LLM nao devolveu). vocab =
    palavras do vocabulario do aluno que aparecem nos textos da
    sessao (as mensagens sao a evidencia; a tabela so e o dicionario).
    nivel = nivel salvo (None sem teste/escolha — nunca inventado).
    unit_id: a sessao nao guarda unidade, entao e sempre None aqui."""
    user_id = current_user["id"]
    session = db.get_session(user_id, session_id)
    if session is None:
        _not_found()
    rows = db.list_messages(user_id, session_id)
    correcoes = []
    textos = []
    ultimo_texto_aluno = None
    n_aluno = 0
    n_tutora = 0
    for row in rows:
        msg = dict(row)
        texto = msg.get("text_en") or ""
        if texto:
            textos.append(texto.lower())
        if msg.get("role") == "user":
            n_aluno += 1
            ultimo_texto_aluno = texto
        elif msg.get("role") == "assistant":
            n_tutora += 1
            bruto = msg.get("correction_json")
            if bruto:
                try:
                    correcao = json.loads(bruto) if isinstance(bruto, str) else bruto
                except (TypeError, ValueError):
                    correcao = None
                if isinstance(correcao, dict) and correcao.get("corrected"):
                    correcoes.append(
                        {
                            "original": correcao.get("original") or ultimo_texto_aluno,
                            "corrected": correcao.get("corrected"),
                            "explanation_pt": correcao.get("explanation_pt") or "",
                        }
                    )
                    # A frase corrigida tambem e evidencia de vocabulario
                    # (faz parte da mensagem, via correction_json).
                    textos.append(str(correcao["corrected"]).lower())
    vocab = []
    for item in db.list_vocab(user_id):
        en = str(dict(item).get("en") or "").strip()
        if en and any(en.lower() in t for t in textos):
            vocab.append(en)
    learning_row = db.get_user_learning(user_id)
    nivel = dict(learning_row).get("nivel") if learning_row is not None else None
    return {
        "turnos": n_tutora if n_tutora else n_aluno,
        "correcoes": correcoes,
        "vocab": vocab,
        "nivel": nivel,
        "unit_id": None,
    }


@router.get("/progress")
def progress(current_user: dict = Depends(get_current_user)):
    return db.get_progress(current_user["id"])


@router.get("/learning/profile")
def learning_profile(current_user: dict = Depends(get_current_user)):
    return _profile_dict(current_user["id"])


@router.post("/learning/onboarding")
def learning_onboarding(
    payload: OnboardingRequest,
    current_user: dict = Depends(get_current_user),
):
    # R3: voz SO e tocada quando vem no payload (settings pode limpar
    # com null explicito; onboarding antigo que omite preserva a salva).
    voz_kwargs = {}
    definidos = payload.model_fields_set
    if "voice_en" in definidos:
        voz_kwargs["voice_en"] = payload.voice_en
    if "voice_pt" in definidos:
        voz_kwargs["voice_pt"] = payload.voice_pt
    db.upsert_user_prefs(
        current_user["id"],
        display_name=payload.display_name,
        goal=payload.goal,
        familiarity=payload.familiarity,
        pt_support=payload.pt_support,
        tutor_style=payload.tutor_style,
        onboarding_done=1,
        conversation_mode=payload.conversation_mode,
        **voz_kwargs,
    )
    if payload.provisional_level:
        db.set_user_learning(
            current_user["id"],
            payload.provisional_level,
            level_source="onboarding",
        )
    return _profile_dict(current_user["id"])
