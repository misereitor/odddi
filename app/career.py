"""Carreira sequencial, independente do dominio e do plano legado."""

import json
import uuid
from contextlib import closing

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field

from app import career_audio, career_diagnosis, career_guidance, career_practice_feedback, db, stt, tts
from app.auth import get_current_user

router = APIRouter(prefix="/api/career", tags=["career"])


class Answer(BaseModel):
    activity_index: int = Field(ge=0)
    answer: str = Field(min_length=1, max_length=4000)


class AudioRequest(BaseModel):
    activity_index: int = Field(ge=0)


class HelpRequest(BaseModel):
    activity_index: int = Field(ge=0)


class SpeechConfirmation(Answer):
    revision_id: int = Field(ge=1)
    run_id: str | None = None


def _lessons(conn, user_id):
    return conn.execute(
        """SELECT l.id, l.title, l.published_revision_id,
                  u.id AS unit_id, u.title AS unit_title,
                  lv.id AS level_id, lv.title AS level_title,
                  p.cursor, p.completed_at
           FROM career_lessons l
           JOIN career_units u ON u.id = l.unit_id
           JOIN career_levels lv ON lv.id = u.level_id
           JOIN career_revisions r ON r.id = l.published_revision_id AND r.lesson_id = l.id
           LEFT JOIN career_progress p ON p.lesson_id = l.id AND p.user_id = ?
           WHERE l.archived = 0 AND u.archived = 0 AND lv.archived = 0
           ORDER BY lv.position, lv.id, u.position, u.id, l.position, l.id""",
        (user_id,),
    ).fetchall()


def _unlocked_lesson(conn, user_id, lesson_id):
    preceding_complete = True
    for lesson in _lessons(conn, user_id):
        if lesson["id"] == lesson_id:
            granted = conn.execute(
                "SELECT 1 FROM career_access_grants WHERE user_id=? AND lesson_id=?",
                (user_id, lesson_id),
            ).fetchone()
            if not preceding_complete and lesson["completed_at"] is None and not granted:
                raise HTTPException(status_code=403, detail="Conclua as aulas anteriores da sequência.")
            return lesson
        if lesson["completed_at"] is None:
            preceding_complete = False
    raise HTTPException(status_code=404, detail="Aula não encontrada.")


def _content(conn, revision_id, lesson_id):
    row = conn.execute(
        "SELECT content_json FROM career_revisions WHERE id = ? AND lesson_id = ?",
        (revision_id, lesson_id),
    ).fetchone()
    try:
        content = json.loads(row["content_json"]) if row else None
        activities = content["activities"]
        if not isinstance(activities, list) or not activities:
            raise ValueError
        for activity in activities:
            if not isinstance(activity, dict) or activity.get("type") not in ("choice", "type", "listen", "write", "speak"):
                raise ValueError
            if not isinstance(activity.get("prompt"), str) or not activity["prompt"].strip():
                raise ValueError
            if any(key in activity and (not isinstance(activity[key], str) or len(activity[key]) > 2000)
                   for key in ("hint", "explanation")):
                raise ValueError
            if activity["type"] in ("choice", "type", "listen"):
                if not isinstance(activity.get("answers"), list) or not activity["answers"]:
                    raise ValueError
                if any(not isinstance(a, str) or not a.strip() for a in activity["answers"]):
                    raise ValueError
            if activity["type"] == "listen" and (
                not isinstance(activity.get("audio_text"), str)
                or not activity["audio_text"].strip()
                or len(activity["audio_text"].strip()) > tts.MAX_TEXT_CHARS
            ):
                raise ValueError
            if activity["type"] == "choice" and (
                not isinstance(activity.get("options"), list)
                or not activity["options"]
                or any(not isinstance(o, str) or not o.strip() for o in activity["options"])
                or any(a not in activity["options"] for a in activity["answers"])
            ):
                raise ValueError
            if "option_feedback" in activity:
                feedback = activity["option_feedback"]
                if (activity["type"] != "choice" or not isinstance(feedback, dict)
                        or any(not isinstance(key, str) or key not in activity["options"]
                               or not isinstance(value, str) or not value.strip() or len(value) > 2000
                               for key, value in feedback.items())):
                    raise ValueError
    except (ValueError, TypeError, KeyError):
        raise HTTPException(status_code=409, detail="Conteúdo da aula indisponível ou inválido.")
    return activities


def _public_activity(activity):
    # Gabaritos nunca saem no payload do aluno.
    return {key: activity[key] for key in ("type", "prompt", "options") if key in activity}


def _state(conn, user_id, lesson_id, replay=False):
    table = "career_replays" if replay else "career_progress"
    progress = conn.execute(
        f"SELECT * FROM {table} WHERE user_id = ? AND lesson_id = ?",
        (user_id, lesson_id),
    ).fetchone()
    if not progress:
        raise HTTPException(status_code=409, detail="Inicie a aula antes da próxima atividade.")
    activities = _content(conn, progress["revision_id"], lesson_id)
    cursor = progress["cursor"]
    if cursor > len(activities) or (cursor == len(activities)) != bool(progress["completed_at"]):
        raise HTTPException(status_code=409, detail="Progresso da aula está inconsistente.")
    return {
        "lesson_id": lesson_id,
        "activity_index": cursor,
        "total": len(activities),
        "completed": bool(progress["completed_at"]),
        "replay": replay,
        "activity": _public_activity(activities[cursor]) if cursor < len(activities) else None,
    }


@router.get("")
def list_career(current_user: dict = Depends(get_current_user)):
    with closing(db.get_connection()) as conn:
        rows = _lessons(conn, current_user["id"])
        grants = {row[0] for row in conn.execute(
            "SELECT lesson_id FROM career_access_grants WHERE user_id=?", (current_user["id"],)
        )}
        preceding_complete = True
        result = []
        for row in rows:
            completed = bool(row["completed_at"])
            result.append({
                "id": row["id"], "title": row["title"],
                "unit_id": row["unit_id"], "unit_title": row["unit_title"],
                "level_id": row["level_id"], "level_title": row["level_title"],
                "status": "completed" if completed else ("available" if preceding_complete or row["id"] in grants else "locked"),
                "activity_index": row["cursor"],
            })
            if not completed:
                preceding_complete = False
        return {"lessons": result}


@router.post("/lessons/{lesson_id}/start")
def start_lesson(lesson_id: str, replay: bool = False, current_user: dict = Depends(get_current_user)):
    user_id = current_user["id"]
    with closing(db.get_connection()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        lesson = _unlocked_lesson(conn, user_id, lesson_id)
        if replay:
            if not lesson["completed_at"]:
                raise HTTPException(status_code=409, detail="Conclua a aula antes da repetição.")
            previous = conn.execute(
                "SELECT * FROM career_replays WHERE user_id=? AND lesson_id=?", (user_id, lesson_id)
            ).fetchone()
            if not previous or previous["completed_at"]:
                revision = lesson["published_revision_id"]
                _content(conn, revision, lesson_id)
                conn.execute(
                    """INSERT INTO career_replays(user_id,lesson_id,revision_id,cursor,completed_at,run_id)
                       VALUES (?,?,?,0,NULL,?) ON CONFLICT(user_id,lesson_id)
                       DO UPDATE SET revision_id=excluded.revision_id,cursor=0,completed_at=NULL,run_id=excluded.run_id""",
                    (user_id, lesson_id, revision, uuid.uuid4().hex))
            return _state(conn, user_id, lesson_id, True)
        existing = conn.execute(
            "SELECT 1 FROM career_progress WHERE user_id = ? AND lesson_id = ?",
            (user_id, lesson_id),
        ).fetchone()
        if not existing:
            _content(conn, lesson["published_revision_id"], lesson_id)
            conn.execute(
                "INSERT INTO career_progress(user_id, lesson_id, revision_id) VALUES (?, ?, ?)",
                (user_id, lesson_id, lesson["published_revision_id"]),
            )
        return _state(conn, user_id, lesson_id)


@router.post("/lessons/{lesson_id}/audio")
def lesson_audio(lesson_id: str, payload: AudioRequest, replay: bool = False, current_user: dict = Depends(get_current_user)):
    user_id = current_user["id"]
    with closing(db.get_connection()) as conn:
        _unlocked_lesson(conn, user_id, lesson_id)
        table = "career_replays" if replay else "career_progress"
        progress = conn.execute(
            f"SELECT * FROM {table} WHERE user_id = ? AND lesson_id = ?",
            (user_id, lesson_id),
        ).fetchone()
        if not progress:
            raise HTTPException(status_code=409, detail="Inicie a aula antes de ouvir o áudio.")
        state = _state(conn, user_id, lesson_id, replay)
        if state["completed"] or payload.activity_index != state["activity_index"]:
            raise HTTPException(status_code=409, detail="Atividade já respondida ou fora de ordem.")
        activity = _content(conn, progress["revision_id"], lesson_id)[progress["cursor"]]
        if activity["type"] != "listen":
            raise HTTPException(status_code=409, detail="Esta atividade não possui áudio.")
        text = activity["audio_text"]
    return career_audio.existing(text) or tts.tts_endpoint(tts.TTSRequest(text=text, lang="en"), current_user)


@router.post("/lessons/{lesson_id}/help")
def lesson_help(lesson_id: str, payload: HelpRequest, replay: bool = False,
                current_user: dict = Depends(get_current_user)):
    """Mostra a resposta somente por solicitação explícita, sem avançar a aula."""
    user_id = current_user["id"]
    with closing(db.get_connection()) as conn:
        _unlocked_lesson(conn, user_id, lesson_id)
        table = "career_replays" if replay else "career_progress"
        progress = conn.execute(f"SELECT * FROM {table} WHERE user_id=? AND lesson_id=?",
                                (user_id, lesson_id)).fetchone()
        if not progress:
            raise HTTPException(status_code=409, detail="Inicie a aula antes de consultar a solução.")
        state = _state(conn, user_id, lesson_id, replay)
        if state["completed"] or state["activity_index"] != payload.activity_index:
            raise HTTPException(status_code=409, detail="Atividade já respondida ou fora de ordem.")
        activity = _content(conn, progress["revision_id"], lesson_id)[payload.activity_index]
        if activity["type"] not in ("choice", "type", "listen"):
            raise HTTPException(status_code=409, detail="Esta prática não possui uma resposta única.")
        return {"answer": activity["answers"][0], "explanation": career_guidance.explanation(activity)}


@router.post("/lessons/{lesson_id}/diagnose")
def diagnose_lesson(lesson_id: str, payload: Answer, replay: bool = False,
                    current_user: dict = Depends(get_current_user)):
    """Explica a resposta solicitada sem registrar tentativa ou avançar."""
    user_id = current_user["id"]
    with closing(db.get_connection()) as conn:
        _unlocked_lesson(conn, user_id, lesson_id)
        table = "career_replays" if replay else "career_progress"
        progress = conn.execute(f"SELECT * FROM {table} WHERE user_id=? AND lesson_id=?",
                                (user_id, lesson_id)).fetchone()
        if not progress:
            raise HTTPException(status_code=409, detail="Inicie a aula antes de consultar a análise.")
        state = _state(conn, user_id, lesson_id, replay)
        if state["completed"] or state["activity_index"] != payload.activity_index:
            raise HTTPException(status_code=409, detail="Atividade já respondida ou fora de ordem.")
        activity = _content(conn, progress["revision_id"], lesson_id)[payload.activity_index]
        if activity["type"] not in ("choice", "type", "listen"):
            raise HTTPException(status_code=409, detail="Esta atividade não possui análise de resposta.")
        if not payload.answer.strip():
            raise HTTPException(status_code=422, detail="Escreva uma resposta antes de consultar a análise.")
        reference = career_guidance.explanation(activity)
    result = career_diagnosis.diagnose(payload.answer, activity["answers"])
    result["feedback"] = career_diagnosis.simple_feedback(activity, payload.answer, reference)
    result["feedback_source"] = "local" if result["feedback"] else "ai"
    if not result["feedback"]:
        result["feedback"] = career_diagnosis.contextual_feedback(activity, payload.answer, reference)
        if not result["feedback"]:
            result["feedback_source"] = "fallback"
    result["reference_explanation"] = reference
    return result


@router.post("/lessons/{lesson_id}/answer")
def answer_lesson(lesson_id: str, payload: Answer, replay: bool = False, current_user: dict = Depends(get_current_user)):
    user_id = current_user["id"]
    with closing(db.get_connection()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        _unlocked_lesson(conn, user_id, lesson_id)
        table = "career_replays" if replay else "career_progress"
        progress = conn.execute(
            f"SELECT * FROM {table} WHERE user_id = ? AND lesson_id = ?",
            (user_id, lesson_id),
        ).fetchone()
        if not progress:
            raise HTTPException(status_code=409, detail="Inicie a aula antes de responder à atividade.")
        state = _state(conn, user_id, lesson_id, replay)
        if state["completed"] or payload.activity_index != state["activity_index"]:
            raise HTTPException(status_code=409, detail="Atividade já respondida ou fora de ordem.")
        activity = _content(conn, progress["revision_id"], lesson_id)[progress["cursor"]]
        if activity["type"] == "speak":
            raise HTTPException(status_code=409, detail="Use o microfone para esta atividade de áudio.")
        if not payload.answer.strip():
            raise HTTPException(status_code=422, detail="Escreva uma resposta antes da próxima atividade.")
        normalize = lambda text: " ".join(text.casefold().split())
        correct = activity["type"] == "write" or normalize(payload.answer) in {normalize(a) for a in activity["answers"]}
        if replay:
            conn.execute(
                """INSERT INTO career_replay_attempts(user_id,lesson_id,revision_id,activity_index,kind,answer,correct,created_at)
                   VALUES (?,?,?,?,?,?,?,?)""",
                (user_id, lesson_id, progress["revision_id"], progress["cursor"], activity["type"],
                 payload.answer, None if activity["type"] == "write" else int(correct), db.utcnow_iso()))
        elif activity["type"] == "write":
            conn.execute(
                """INSERT INTO career_practice_attempts(user_id,lesson_id,activity_index,kind,answer,created_at)
                   VALUES (?,?,?,'write',?,?)""",
                (user_id, lesson_id, progress["cursor"], payload.answer, db.utcnow_iso()))
        else:
            conn.execute(
                """INSERT INTO career_attempts(user_id, lesson_id, activity_index, answer, correct, created_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (user_id, lesson_id, progress["cursor"], payload.answer, int(correct), db.utcnow_iso()),
            )
        if correct:
            next_cursor = progress["cursor"] + 1
            completed_at = db.utcnow_iso() if next_cursor == state["total"] else None
            conn.execute(
                f"UPDATE {table} SET cursor = ?, completed_at = ? WHERE user_id = ? AND lesson_id = ?",
                (next_cursor, completed_at, user_id, lesson_id),
            )
        guidance = ({"explanation": career_guidance.explanation(activity)} if correct and activity["type"] != "write"
                    else {"hint": career_guidance.hint(activity, payload.answer)} if not correct else {})
        result = {"correct": correct, "evaluation": "practice" if activity["type"] == "write" else "checked", **guidance,
                  **_state(conn, user_id, lesson_id, replay)}
    if activity["type"] == "write":
        result["practice_answer"] = payload.answer
        result["feedback"] = career_practice_feedback.feedback(activity["prompt"], payload.answer)
    return result


@router.post("/lessons/{lesson_id}/speak")
def speak_lesson(lesson_id: str, activity_index: int = Form(ge=0),
                 file: UploadFile = File(), replay: bool = Form(False), preview: bool = Form(False),
                 current_user: dict = Depends(get_current_user)):
    user_id = current_user["id"]
    table = "career_replays" if replay else "career_progress"

    def current_speech(conn):
        _unlocked_lesson(conn, user_id, lesson_id)
        progress = conn.execute(
            f"SELECT * FROM {table} WHERE user_id=? AND lesson_id=?", (user_id, lesson_id)
        ).fetchone()
        if not progress:
            raise HTTPException(status_code=409, detail="Inicie a aula antes de gravar o áudio.")
        state = _state(conn, user_id, lesson_id, replay)
        if state["completed"] or activity_index != state["activity_index"]:
            raise HTTPException(status_code=409, detail="Atividade já respondida ou fora de ordem.")
        activity = _content(conn, progress["revision_id"], lesson_id)[activity_index]
        if activity["type"] != "speak":
            raise HTTPException(status_code=409, detail="Esta atividade não é de fala.")
        return state, progress, activity

    with closing(db.get_connection()) as conn:
        _, initial, activity = current_speech(conn)
        run_id = initial["run_id"] if replay else None
    response = stt.stt_endpoint(current_user=current_user, file=file, audio=None, lang="en",
                                provider=None, client_turn_id=None, session_id=None, context=None)
    transcript = str(json.loads(response.body).get("transcript") or "").strip()
    if not transcript:
        raise HTTPException(status_code=422, detail="Nenhuma fala reconhecida. Grave o áudio novamente.")
    with closing(db.get_connection()) as conn:
        state, progress, _ = current_speech(conn)
        if replay and progress["run_id"] != run_id:
            raise HTTPException(status_code=409, detail="A repetição foi reiniciada. Grave novamente.")
    feedback = career_practice_feedback.feedback(activity["prompt"], transcript, speech=True)
    if not preview:
        result = confirm_speech(lesson_id, SpeechConfirmation(activity_index=activity_index,
                                answer=transcript, revision_id=initial["revision_id"],
                                run_id=run_id), replay, current_user)
        result["feedback"] = feedback
        return result
    return {"transcript": transcript, "revision_id": initial["revision_id"], "run_id": run_id,
            "feedback": feedback}


@router.post("/lessons/{lesson_id}/speak/confirm")
def confirm_speech(lesson_id: str, payload: SpeechConfirmation, replay: bool = False,
                   current_user: dict = Depends(get_current_user)):
    user_id = current_user["id"]
    activity_index = payload.activity_index
    transcript = payload.answer.strip()
    if not transcript:
        raise HTTPException(status_code=422, detail="A transcrição não pode estar vazia.")
    table = "career_replays" if replay else "career_progress"
    with closing(db.get_connection()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        _unlocked_lesson(conn, user_id, lesson_id)
        progress = conn.execute(f"SELECT * FROM {table} WHERE user_id=? AND lesson_id=?",
                                (user_id, lesson_id)).fetchone()
        if not progress:
            raise HTTPException(status_code=409, detail="Inicie a aula antes de confirmar a gravação.")
        if progress["revision_id"] != payload.revision_id or (replay and progress["run_id"] != payload.run_id):
            raise HTTPException(status_code=409, detail="A versão da atividade mudou. Grave novamente.")
        state = _state(conn, user_id, lesson_id, replay)
        if state["completed"] or activity_index != state["activity_index"]:
            raise HTTPException(status_code=409, detail="Atividade já respondida ou fora de ordem.")
        if _content(conn, progress["revision_id"], lesson_id)[activity_index]["type"] != "speak":
            raise HTTPException(status_code=409, detail="Esta atividade não é de fala.")
        if replay:
            conn.execute(
                """INSERT INTO career_replay_attempts(user_id,lesson_id,revision_id,activity_index,kind,answer,correct,created_at)
                   VALUES (?,?,?,?,'speak',?,NULL,?)""",
                (user_id, lesson_id, progress["revision_id"], activity_index, transcript, db.utcnow_iso()))
        else:
            conn.execute(
                """INSERT INTO career_practice_attempts(user_id,lesson_id,activity_index,kind,answer,created_at)
                   VALUES (?,?,?,'speak',?,?)""", (user_id, lesson_id, activity_index, transcript, db.utcnow_iso()))
        cursor = activity_index + 1
        conn.execute(
            f"UPDATE {table} SET cursor=?, completed_at=? WHERE user_id=? AND lesson_id=?",
            (cursor, db.utcnow_iso() if cursor == state["total"] else None, user_id, lesson_id))
        return {"correct": True, "evaluation": "practice", "transcript": transcript,
                **_state(conn, user_id, lesson_id, replay)}


@router.post("/lessons/{lesson_id}/speak/example")
def speech_example(lesson_id: str, payload: HelpRequest, replay: bool = False,
                   audio: bool = False, current_user: dict = Depends(get_current_user)):
    user_id = current_user["id"]
    table = "career_replays" if replay else "career_progress"
    with closing(db.get_connection()) as conn:
        _unlocked_lesson(conn, user_id, lesson_id)
        progress = conn.execute(f"SELECT * FROM {table} WHERE user_id=? AND lesson_id=?",
                                (user_id, lesson_id)).fetchone()
        if not progress:
            raise HTTPException(status_code=409, detail="Inicie a aula antes de consultar a sugestão.")
        state = _state(conn, user_id, lesson_id, replay)
        if state["completed"] or state["activity_index"] != payload.activity_index:
            raise HTTPException(status_code=409, detail="Atividade já respondida ou fora de ordem.")
        activity = _content(conn, progress["revision_id"], lesson_id)[payload.activity_index]
        if activity["type"] != "speak":
            raise HTTPException(status_code=409, detail="Esta atividade não é de fala.")
        revision_id = progress["revision_id"]
    example = career_audio.speech_example(revision_id, payload.activity_index, activity["prompt"])
    if not example:
        raise HTTPException(status_code=503, detail="Não foi possível gerar um exemplo agora.")
    if audio:
        return career_audio.audio(example, current_user)
    return {"example": example}
