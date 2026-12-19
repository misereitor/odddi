"""Organização segura dos pacotes originais e conteúdo avançado C2."""

import json
from contextlib import closing

from app import career, db


C2_ACTIVITIES = [
    {"type": "choice", "prompt": "Qual frase distingue uma correlação de uma conclusão causal?",
     "options": ["The pattern is suggestive, but it does not establish causation.",
                 "The pattern proves causation in every case.", "The pattern makes evidence unnecessary."],
     "answers": ["The pattern is suggestive, but it does not establish causation."]},
    {"type": "type", "prompt": "Complete: The results are encouraging, ___ they should be interpreted cautiously. (ainda assim)",
     "answers": ["yet", "nevertheless"]},
    {"type": "listen", "prompt": "Ouça e escreva a frase.",
     "audio_text": "A plausible explanation is not necessarily the only one",
     "answers": ["A plausible explanation is not necessarily the only one"]},
    {"type": "choice", "prompt": "Qual expressão apresenta uma concessão sem abandonar a tese?",
     "options": ["Admittedly, the approach has limitations; even so, it is worth considering.",
                 "The approach has limitations, therefore every alternative is identical.",
                 "The approach is the only conceivable option."],
     "answers": ["Admittedly, the approach has limitations; even so, it is worth considering."]},
    {"type": "speak", "prompt": "Em inglês, avalie uma decisão complexa, distinguindo evidências, hipóteses e consequências possíveis."},
    {"type": "write", "prompt": "Escreva uma análise em inglês de uma decisão complexa, apresentando duas interpretações, limites das evidências e uma conclusão ponderada."},
]

OLD_LEVELS = [
    "pilot-a1", "original-1-a2", "original-1-b1", "original-1-b2", "original-1-c1",
    "original-2-a1", "original-2-a2", "original-2-b1", "original-2-b2", "original-2-c1",
]
ORDERED_LEVELS = [
    "pilot-a1", "original-2-a1", "original-1-a2", "original-2-a2",
    "original-1-b1", "original-2-b1", "original-1-b2", "original-2-b2",
    "original-1-c1", "original-2-c1",
]


def install():
    """Reordena apenas posições originais intactas e acrescenta C2 sem sobrescrever."""
    with closing(db.get_connection()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        if not conn.execute("SELECT 1 FROM career_content_packs WHERE id='original-levels-2'").fetchone():
            return
        reordered = conn.execute(
            "SELECT 1 FROM career_content_packs WHERE id='original-order-1'"
        ).fetchone()
        rows = conn.execute(
            "SELECT id,position FROM career_levels WHERE id != 'original-3-c2' ORDER BY position,id"
        ).fetchall()
        if not reordered and [(r["id"], r["position"]) for r in rows] == list(zip(OLD_LEVELS, range(1, 11))):
            # Preserve a primeira aula disponível sob a ordem antiga, mesmo que
            # a nova ordem coloque atividades incompletas antes dela.
            for user in conn.execute("SELECT DISTINCT user_id FROM career_progress").fetchall():
                user_id = user["user_id"]
                for lesson in career._lessons(conn, user_id):
                    if not lesson["completed_at"]:
                        conn.execute("INSERT OR IGNORE INTO career_access_grants(user_id,lesson_id) VALUES (?,?)",
                                     (user_id, lesson["id"]))
                        break
            for position, level_id in enumerate(ORDERED_LEVELS, 1):
                conn.execute("UPDATE career_levels SET position=? WHERE id=?", (position, level_id))
            conn.execute("INSERT INTO career_content_packs(id,installed_at) VALUES ('original-order-1',?)",
                         (db.utcnow_iso(),))
        if conn.execute("SELECT 1 FROM career_content_packs WHERE id='original-c2-1'").fetchone():
            return
        for table, entity_id in (("career_levels", "original-3-c2"),
                                 ("career_units", "original-3-c2-unit"),
                                 ("career_lessons", "original-3-c2-lesson")):
            if conn.execute(f"SELECT 1 FROM {table} WHERE id=?", (entity_id,)).fetchone():
                return
        position = conn.execute("SELECT COALESCE(MAX(position),0)+1 FROM career_levels").fetchone()[0]
        conn.execute("INSERT INTO career_levels(id,title,position) VALUES ('original-3-c2','C2',?)", (position,))
        conn.execute("INSERT INTO career_units(id,level_id,title,position) VALUES "
                     "('original-3-c2-unit','original-3-c2','Análise e interpretação',1)")
        conn.execute("INSERT INTO career_lessons(id,unit_id,title,position) VALUES "
                     "('original-3-c2-lesson','original-3-c2-unit','Avaliar evidências complexas',1)")
        revision = conn.execute(
            "INSERT INTO career_revisions(lesson_id,content_json,created_at) VALUES (?,?,?)",
            ("original-3-c2-lesson", json.dumps({"activities": C2_ACTIVITIES}, ensure_ascii=False), db.utcnow_iso()),
        ).lastrowid
        career._content(conn, revision, "original-3-c2-lesson")
        conn.execute("UPDATE career_lessons SET published_revision_id=? WHERE id='original-3-c2-lesson'", (revision,))
        conn.execute("INSERT INTO career_content_packs(id,installed_at) VALUES ('original-c2-1',?)", (db.utcnow_iso(),))
