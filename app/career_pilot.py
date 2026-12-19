"""Conteúdo original inicial; nunca altera um catálogo já existente."""

import json
from contextlib import closing

from app import career, db


LESSONS = [
    ("pilot-greetings", "Cumprimentar e se apresentar", [
        {"type": "choice", "prompt": "Qual saudação você usaria ao chegar?",
         "options": ["Hello", "Goodbye", "Tomorrow"], "answers": ["Hello"]},
        {"type": "type", "prompt": "Escreva em inglês: Olá", "answers": ["Hello", "Hi"]},
        {"type": "speak", "prompt": "Diga em inglês uma saudação e seu nome. Exemplo: Hello, I'm Ana."},
        {"type": "write", "prompt": "Escreva uma apresentação curta em inglês com seu nome."},
    ]),
    ("pilot-meeting", "Conhecer alguém", [
        {"type": "listen", "prompt": "Ouça e escreva a frase em inglês.",
         "audio_text": "Nice to meet you", "answers": ["Nice to meet you"]},
        {"type": "choice", "prompt": "Qual frase pergunta o nome de alguém?",
         "options": ["What's your name?", "Where is the book?", "Good night."],
         "answers": ["What's your name?"]},
        {"type": "speak", "prompt": "Pergunte o nome de alguém em inglês."},
        {"type": "write", "prompt": "Escreva duas falas curtas de uma conversa de apresentação em inglês."},
    ]),
]

NEXT_LEVELS = [
    ("a2", "A2", "Planos do fim de semana", "Combinar uma atividade", [
        {"type": "choice", "prompt": "Qual frase faz um convite?",
         "options": ["Would you like to visit the park?", "I visited the park yesterday.", "The park is green."],
         "answers": ["Would you like to visit the park?"]},
        {"type": "listen", "prompt": "Ouça e escreva a frase.",
         "audio_text": "Let's meet on Saturday", "answers": ["Let's meet on Saturday"]},
        {"type": "speak", "prompt": "Convide alguém em inglês para uma atividade no fim de semana."},
        {"type": "write", "prompt": "Escreva duas frases em inglês sobre seus planos para o fim de semana."},
    ]),
    ("b1", "B1", "Experiências e escolhas", "Relatar uma experiência", [
        {"type": "choice", "prompt": "Escolha a frase que relata uma experiência passada.",
         "options": ["I learned to cook last year.", "I will learn to cook.", "I learn every day."],
         "answers": ["I learned to cook last year."]},
        {"type": "type", "prompt": "Complete em inglês: Last year I ___ a new skill. (aprendi)",
         "answers": ["learned", "learnt"]},
        {"type": "speak", "prompt": "Conte em inglês algo que você aprendeu e explique por quê."},
        {"type": "write", "prompt": "Descreva em inglês uma experiência passada e o que ela ensinou a você."},
    ]),
    ("b2", "B2", "Ideias e argumentos", "Apresentar uma opinião", [
        {"type": "choice", "prompt": "Qual expressão apresenta uma opinião?",
         "options": ["In my view,", "Last Tuesday,", "At the station,"], "answers": ["In my view,"]},
        {"type": "listen", "prompt": "Ouça e escreva a frase.",
         "audio_text": "There are advantages and disadvantages",
         "answers": ["There are advantages and disadvantages"]},
        {"type": "speak", "prompt": "Em inglês, apresente uma vantagem e uma desvantagem de estudar em grupo."},
        {"type": "write", "prompt": "Em inglês, defenda sua preferência entre estudar sozinho e em grupo, incluindo um contraponto."},
    ]),
    ("c1", "C1", "Perspectivas e nuances", "Qualificar um argumento", [
        {"type": "choice", "prompt": "Qual expressão introduz uma ressalva?",
         "options": ["That said,", "For instance,", "In addition,"], "answers": ["That said,"]},
        {"type": "type", "prompt": "Complete: The proposal is useful; ___, it has limitations. (no entanto)",
         "answers": ["however", "nevertheless"]},
        {"type": "speak", "prompt": "Em inglês, discuta uma mudança em sua comunidade, reconhecendo perspectivas diferentes."},
        {"type": "write", "prompt": "Escreva em inglês um argumento sobre uma mudança em sua comunidade, com ressalva e conclusão."},
    ]),
]


def seed_empty_catalog():
    with closing(db.get_connection()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        if any(conn.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone() for table in (
            "career_levels", "career_units", "career_lessons", "career_revisions", "career_progress"
        )):
            return False
        conn.execute("INSERT INTO career_levels(id,title,position) VALUES ('pilot-a1','A1',1)")
        conn.execute("INSERT INTO career_units(id,level_id,title,position) VALUES "
                     "('pilot-introductions','pilot-a1','Primeiros encontros',1)")
        for position, (lesson_id, title, activities) in enumerate(LESSONS, 1):
            conn.execute("INSERT INTO career_lessons(id,unit_id,title,position) VALUES (?,?,?,?)",
                         (lesson_id, "pilot-introductions", title, position))
            revision = conn.execute(
                "INSERT INTO career_revisions(lesson_id,content_json,created_at) VALUES (?,?,?)",
                (lesson_id, json.dumps({"activities": activities}, ensure_ascii=False), db.utcnow_iso())
            ).lastrowid
            career._content(conn, revision, lesson_id)
            conn.execute("UPDATE career_lessons SET published_revision_id=? WHERE id=?", (revision, lesson_id))
        return True


def install_next_levels():
    """Acrescenta um pacote uma única vez, sempre após o catálogo existente."""
    with closing(db.get_connection()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        if conn.execute("SELECT 1 FROM career_content_packs WHERE id='original-levels-1'").fetchone():
            return False
        if not conn.execute("SELECT 1 FROM career_units WHERE id='pilot-introductions' AND level_id='pilot-a1'").fetchone():
            return False
        for code, _, _, _, _ in NEXT_LEVELS:
            for table, entity_id in (("career_levels", f"original-1-{code}"),
                                     ("career_units", f"original-1-{code}-unit"),
                                     ("career_lessons", f"original-1-{code}-lesson")):
                if conn.execute(f"SELECT 1 FROM {table} WHERE id=?", (entity_id,)).fetchone():
                    return False
        position = conn.execute("SELECT COALESCE(MAX(position),0) FROM career_levels").fetchone()[0]
        for code, title, unit_title, lesson_title, activities in NEXT_LEVELS:
            position += 1
            level_id, unit_id, lesson_id = f"original-1-{code}", f"original-1-{code}-unit", f"original-1-{code}-lesson"
            conn.execute("INSERT INTO career_levels(id,title,position) VALUES (?,?,?)", (level_id, title, position))
            conn.execute("INSERT INTO career_units(id,level_id,title,position) VALUES (?,?,?,1)", (unit_id, level_id, unit_title))
            conn.execute("INSERT INTO career_lessons(id,unit_id,title,position) VALUES (?,?,?,1)", (lesson_id, unit_id, lesson_title))
            revision = conn.execute("INSERT INTO career_revisions(lesson_id,content_json,created_at) VALUES (?,?,?)",
                                    (lesson_id, json.dumps({"activities": activities}, ensure_ascii=False), db.utcnow_iso())).lastrowid
            career._content(conn, revision, lesson_id)
            conn.execute("UPDATE career_lessons SET published_revision_id=? WHERE id=?", (revision, lesson_id))
        conn.execute("INSERT INTO career_content_packs(id,installed_at) VALUES ('original-levels-1',?)", (db.utcnow_iso(),))
        return True
