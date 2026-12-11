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
from pydantic import BaseModel, Field

from app import db
from app.auth import get_current_user

router = APIRouter(prefix="/api", tags=["learning"])


class ReviewRequest(BaseModel):
    grade: int = Field(ge=0, le=5)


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


@router.get("/progress")
def progress(current_user: dict = Depends(get_current_user)):
    return db.get_progress(current_user["id"])
