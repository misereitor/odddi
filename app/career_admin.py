"""Gestão da carreira: entidades arquiváveis e revisões imutáveis."""

import json
from contextlib import closing
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from app import admin, career, career_audio, db
from app.auth import get_current_user

router = APIRouter(prefix="/api/admin/career", tags=["career-admin"])


def require_master(user: dict = Depends(get_current_user)):
    if not admin.is_master(user):
        raise HTTPException(status_code=403, detail="Acesso restrito ao usuário mestre.")
    return user


class Entity(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    title: str = Field(min_length=1, max_length=160)
    position: int = Field(ge=0, le=1000000)
    parent_id: str | None = Field(default=None, min_length=1, max_length=80)
    archived: bool = False


class Revision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    content: dict[str, Any]


TABLES = {
    "levels": ("career_levels", None),
    "units": ("career_units", "level_id"),
    "lessons": ("career_lessons", "unit_id"),
}
Kind = Literal["levels", "units", "lessons"]


def _active_impacts(conn):
    """Aulas em andamento e seus pré-requisitos ainda não concluídos."""
    active = conn.execute(
        """SELECT user_id,lesson_id,0 AS replay FROM career_progress WHERE completed_at IS NULL
           UNION ALL
           SELECT user_id,lesson_id,1 AS replay FROM career_replays WHERE completed_at IS NULL"""
    ).fetchall()
    result = {}
    for row in active:
        user_id, lesson_id, replay = row["user_id"], row["lesson_id"], row["replay"]
        rows = career._lessons(conn, user_id)
        prior = set()
        visible = False
        for lesson in rows:
            if lesson["id"] == lesson_id:
                visible = True
                break
            if not lesson["completed_at"]:
                prior.add(lesson["id"])
        result[(user_id, lesson_id, replay)] = (visible, set() if replay else prior)
    return result


def _protect_active(conn, before):
    after = _active_impacts(conn)
    for key, (visible, missing) in before.items():
        now_visible, now_missing = after[key]
        if (visible and not now_visible) or (visible and now_missing - missing):
            raise HTTPException(status_code=409, detail="A alteração afetaria uma aula em andamento ou seus pré-requisitos.")


def _check_id(entity_id):
    import re
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", entity_id):
        raise HTTPException(status_code=422, detail="ID deve conter apenas letras, números, hífen ou sublinhado.")


@router.get("")
def catalog(_user: dict = Depends(require_master)):
    with closing(db.get_connection()) as conn:
        result = {}
        for kind, (table, _) in TABLES.items():
            result[kind] = [dict(row) for row in conn.execute(
                f"SELECT * FROM {table} ORDER BY position, id"
            )]
        return result


@router.put("/{kind}/{entity_id}")
def save_entity(kind: Kind, entity_id: str, payload: Entity, _user: dict = Depends(require_master)):
    _check_id(entity_id)
    table, parent_column = TABLES[kind]
    if bool(parent_column) != bool(payload.parent_id):
        raise HTTPException(status_code=422, detail="Informe o identificador do nível ou unidade superior.")
    with closing(db.get_connection()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        before = _active_impacts(conn)
        current = conn.execute(f"SELECT * FROM {table} WHERE id = ?", (entity_id,)).fetchone()
        if parent_column:
            parent_table = "career_levels" if kind == "units" else "career_units"
            if not conn.execute(f"SELECT 1 FROM {parent_table} WHERE id = ?", (payload.parent_id,)).fetchone():
                raise HTTPException(status_code=404, detail="Nível ou unidade superior não encontrado.")
        if current:
            if parent_column:
                conn.execute(f"UPDATE {table} SET title=?, position=?, archived=?, {parent_column}=? WHERE id=?",
                             (payload.title, payload.position, int(payload.archived), payload.parent_id, entity_id))
            else:
                conn.execute(f"UPDATE {table} SET title=?, position=?, archived=? WHERE id=?",
                             (payload.title, payload.position, int(payload.archived), entity_id))
        elif parent_column:
            conn.execute(f"INSERT INTO {table}(id,title,position,archived,{parent_column}) VALUES (?,?,?,?,?)",
                         (entity_id, payload.title, payload.position, int(payload.archived), payload.parent_id))
        else:
            conn.execute(f"INSERT INTO {table}(id,title,position,archived) VALUES (?,?,?,?)",
                         (entity_id, payload.title, payload.position, int(payload.archived)))
        _protect_active(conn, before)
        return dict(conn.execute(f"SELECT * FROM {table} WHERE id = ?", (entity_id,)).fetchone())


@router.get("/lessons/{lesson_id}/revisions")
def list_revisions(lesson_id: str, _user: dict = Depends(require_master)):
    with closing(db.get_connection()) as conn:
        if not conn.execute("SELECT 1 FROM career_lessons WHERE id=?", (lesson_id,)).fetchone():
            raise HTTPException(status_code=404, detail="Aula não encontrada.")
        rows = conn.execute(
            "SELECT id, lesson_id, content_json, created_at FROM career_revisions WHERE lesson_id=? ORDER BY id DESC",
            (lesson_id,),
        ).fetchall()
        return [{"id": row["id"], "lesson_id": row["lesson_id"],
                 "content": json.loads(row["content_json"]), "created_at": row["created_at"]} for row in rows]


@router.post("/lessons/{lesson_id}/revisions", status_code=201)
def create_revision(lesson_id: str, payload: Revision, _user: dict = Depends(require_master)):
    try:
        content = json.dumps(payload.content, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError):
        raise HTTPException(status_code=422, detail="O conteúdo do rascunho é inválido.")
    if len(content.encode("utf-8")) > 100000:
        raise HTTPException(status_code=422, detail="Rascunho excede o limite de 100 KB permitido na edição.")
    with closing(db.get_connection()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        if not conn.execute("SELECT 1 FROM career_lessons WHERE id=?", (lesson_id,)).fetchone():
            raise HTTPException(status_code=404, detail="Aula não encontrada.")
        created_at = db.utcnow_iso()
        revision = conn.execute(
            "INSERT INTO career_revisions(lesson_id,content_json,created_at) VALUES (?,?,?)",
            (lesson_id, content, created_at),
        ).lastrowid
        return {"id": revision, "lesson_id": lesson_id, "created_at": created_at}


@router.post("/lessons/{lesson_id}/revisions/{revision_id}/publish")
def publish_revision(lesson_id: str, revision_id: int, _user: dict = Depends(require_master)):
    # Não mantém uma transação SQLite aberta enquanto o serviço de voz trabalha.
    with closing(db.get_connection()) as conn:
        if not conn.execute("SELECT 1 FROM career_revisions WHERE id=? AND lesson_id=?",
                            (revision_id, lesson_id)).fetchone():
            raise HTTPException(status_code=404, detail="Aula ou versão não encontrada.")
        activities = career._content(conn, revision_id, lesson_id)
    try:
        for activity in activities:
            if activity["type"] == "listen":
                career_audio.audio(activity["audio_text"], _user)
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Não foi possível preparar o áudio; a versão não foi publicada.") from exc
    with closing(db.get_connection()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        before = _active_impacts(conn)
        lesson = conn.execute("SELECT * FROM career_lessons WHERE id=?", (lesson_id,)).fetchone()
        if not lesson or not conn.execute(
            "SELECT 1 FROM career_revisions WHERE id=? AND lesson_id=?", (revision_id, lesson_id)
        ).fetchone():
            raise HTTPException(status_code=404, detail="Aula ou versão não encontrada.")
        career._content(conn, revision_id, lesson_id)
        conn.execute("UPDATE career_lessons SET published_revision_id=? WHERE id=?", (revision_id, lesson_id))
        _protect_active(conn, before)
        return {"lesson_id": lesson_id, "published_revision_id": revision_id}
