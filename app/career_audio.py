"""Áudios persistentes de conteúdo da carreira, separados do cache TTS."""

import fcntl
import hashlib
import json
import os
import tempfile
from pathlib import Path

from fastapi.responses import FileResponse

from app import db, tts


def directory():
    return Path(os.environ.get("CAREER_AUDIO_DIR") or Path(db.db_path()).parent / "career-audio")


def existing(text):
    folder = directory()
    key = hashlib.sha256(text.encode("utf-8")).hexdigest()
    target = folder / (key + ".audio")
    if not target.is_file() or not target.stat().st_size:
        return None
    media_file = folder / (key + ".type")
    return FileResponse(target, media_type=media_file.read_text(encoding="utf-8") if media_file.exists() else "audio/wav")


def speech_example(revision_id, index, prompt):
    from app import career_practice_feedback
    folder = directory()
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"example-{revision_id}-{index}.json"
    with (folder / f"example-{revision_id}-{index}.lock").open("a+b") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))["example"]
        example = career_practice_feedback.example(prompt)
        if not example:
            return None
        fd, name = tempfile.mkstemp(dir=folder, prefix=".career-example-")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as output:
                json.dump({"example": example}, output, ensure_ascii=False)
            os.replace(name, path)
        finally:
            if os.path.exists(name):
                os.unlink(name)
        return example


def audio(text, user):
    """Gera uma vez por texto e preserva o arquivo fora do cache descartável."""
    folder = directory()
    folder.mkdir(parents=True, exist_ok=True)
    key = hashlib.sha256(text.encode("utf-8")).hexdigest()
    target = folder / (key + ".audio")
    lock = folder / (key + ".lock")
    with lock.open("a+b") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        if not target.is_file() or not target.stat().st_size:
            response = tts.tts_endpoint(tts.TTSRequest(text=text, lang="en"), user)
            if not isinstance(response, FileResponse):
                raise RuntimeError("O serviço de voz não retornou um arquivo de áudio.")
            source = Path(response.path)
            data = source.read_bytes()
            if not data:
                raise RuntimeError("O serviço de voz retornou um áudio vazio.")
            fd, name = tempfile.mkstemp(dir=folder, prefix=".career-audio-")
            try:
                with os.fdopen(fd, "wb") as output:
                    output.write(data)
                media = response.media_type or "audio/wav"
                (folder / (key + ".type")).write_text(media, encoding="utf-8")
                os.replace(name, target)
            finally:
                if os.path.exists(name):
                    os.unlink(name)
    media_file = folder / (key + ".type")
    return FileResponse(target, media_type=media_file.read_text(encoding="utf-8") if media_file.exists() else "audio/wav")
