"""Persistencia de aprendizado (Todo 5): historico, correcoes, vocab SRS.

Router fino sobre os helpers user-filtered de app/db.py. Regras:
- Todo endpoint exige sessao (get_current_user); user_id vem da sessao,
  nunca do payload.
- Anti-enumeracao: conversa/vocab de outro usuario -> 404 (nao 403).
- Sem LLM aqui: POST messages e payload-driven (hook do Todo 4). Se o
  payload traz reply_en/correction/new_vocab, tudo persiste na mesma
  transacao (db.persist_message_exchange); se nao traz, salva so a
  mensagem do aluno (Todo 4 gera a resposta depois).
- Vocab SRS = SM-2 simplificado em db.review_vocab (documentado la):
  grade 0..3, erro releitura imediata, acerto adia 1d/6d/intervalo*ease.
"""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator

from app import db
from app.auth import get_current_user

router = APIRouter(prefix="/api", tags=["learning"])


def _strip_required(value: str) -> str:
    value = (value or "").strip()
    if not value:
        raise ValueError("campo vazio")
    return value


class CreateConversationRequest(BaseModel):
    titulo: str | None = None


class CorrectionIn(BaseModel):
    original: str | None = None
    corrected: str = Field(min_length=1)
    explanation_pt: str = Field(min_length=1)

    @field_validator("corrected", "explanation_pt")
    @classmethod
    def check_not_empty(cls, v: str) -> str:
        return _strip_required(v)


class NewVocabIn(BaseModel):
    # Aceita o formato do Todo 5 (word/translation_pt) e o do contrato do
    # Todo 4 (en/pt); o router normaliza p/ word/translation_pt/example_en.
    word: str | None = None
    en: str | None = None
    translation_pt: str | None = None
    pt: str | None = None
    example_en: str | None = None


class PostMessageRequest(BaseModel):
    content_en: str = Field(min_length=1)
    reply_en: str | None = None
    correction: CorrectionIn | None = None
    new_vocab: list[NewVocabIn] | None = None

    @field_validator("content_en")
    @classmethod
    def check_content_en(cls, v: str) -> str:
        return _strip_required(v)

    @field_validator("reply_en")
    @classmethod
    def normalize_reply_en(cls, v: str | None) -> str | None:
        if v is None:
            return None
        v = v.strip()
        return v or None


class ReviewRequest(BaseModel):
    grade: int = Field(ge=0, le=3)


def _conversation_dict(row) -> dict:
    return dict(row)


def _message_dict(row) -> dict:
    return dict(row)


def _correction_dict(row) -> dict:
    return dict(row)


def _vocab_dict(row) -> dict:
    return dict(row)


def _normalized_vocab(items) -> list[dict]:
    normalized = []
    for item in items or []:
        word = (item.word or item.en or "").strip()
        if not word:
            raise HTTPException(status_code=422, detail="new_vocab: palavra vazia")
        normalized.append(
            {
                "word": word,
                "translation_pt": item.translation_pt if item.translation_pt is not None else item.pt,
                "example_en": item.example_en,
            }
        )
    return normalized


def _not_found():
    raise HTTPException(status_code=404, detail="Nao encontrado")


@router.post("/conversations", status_code=201)
def create_conversation(
    payload: CreateConversationRequest,
    current_user: dict = Depends(get_current_user),
):
    row = db.create_conversation(current_user["id"], payload.titulo)
    return _conversation_dict(row)


@router.get("/conversations")
def list_conversations(current_user: dict = Depends(get_current_user)):
    return [_conversation_dict(r) for r in db.list_conversations(current_user["id"])]


@router.get("/conversations/{conversation_id}/messages")
def list_messages(
    conversation_id: int,
    current_user: dict = Depends(get_current_user),
):
    try:
        rows = db.list_messages(current_user["id"], conversation_id)
    except LookupError:
        _not_found()
    corrections_by_message = db.list_corrections_for_messages(
        current_user["id"], [r["id"] for r in rows]
    )
    result = []
    for row in rows:
        msg = _message_dict(row)
        msg["corrections"] = [
            _correction_dict(c) for c in corrections_by_message.get(row["id"], [])
        ]
        result.append(msg)
    return result


@router.post("/conversations/{conversation_id}/messages", status_code=201)
def post_message(
    conversation_id: int,
    payload: PostMessageRequest,
    current_user: dict = Depends(get_current_user),
):
    try:
        result = db.persist_message_exchange(
            current_user["id"],
            conversation_id,
            payload.content_en,
            reply_en=payload.reply_en,
            correction=(
                {
                    "original": payload.correction.original,
                    "corrected": payload.correction.corrected,
                    "explanation_pt": payload.correction.explanation_pt,
                }
                if payload.correction
                else None
            ),
            new_vocab=_normalized_vocab(payload.new_vocab),
        )
    except LookupError:
        _not_found()
    return {
        "user_message": _message_dict(result["user_message"]),
        "assistant_message": (
            _message_dict(result["assistant_message"])
            if result["assistant_message"] is not None
            else None
        ),
        "correction": (
            _correction_dict(result["correction"])
            if result["correction"] is not None
            else None
        ),
    }


@router.get("/vocab/due")
def vocab_due(current_user: dict = Depends(get_current_user)):
    return [_vocab_dict(r) for r in db.get_due_vocab(current_user["id"])]


@router.post("/vocab/{vocab_id}/review")
def vocab_review(
    vocab_id: int,
    payload: ReviewRequest,
    current_user: dict = Depends(get_current_user),
):
    row = db.review_vocab(current_user["id"], vocab_id, payload.grade)
    if row is None:
        _not_found()
    return _vocab_dict(row)


@router.get("/progress")
def progress(current_user: dict = Depends(get_current_user)):
    return db.get_progress(current_user["id"])
