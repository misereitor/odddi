"""Pacote adicional original, instalado somente após o catálogo existente."""

import json
from contextlib import closing

from app import career, db


LESSONS = [
    ("a1", "A1", "Rotina diária", "Falar sobre a manhã", [
        {"type": "choice", "prompt": "Qual frase significa que você toma café pela manhã?",
         "options": ["I drink coffee in the morning.", "I sleep at school.", "I read at night."],
         "answers": ["I drink coffee in the morning."]},
        {"type": "type", "prompt": "Complete: I ___ breakfast at home. (tomo)",
         "answers": ["have", "eat"]},
        {"type": "listen", "prompt": "Ouça e escreva a frase.",
         "audio_text": "I wake up at seven", "answers": ["I wake up at seven"]},
        {"type": "choice", "prompt": "Qual palavra indica a manhã?",
         "options": ["morning", "evening", "night"], "answers": ["morning"]},
        {"type": "speak", "prompt": "Diga em inglês a que horas você acorda."},
        {"type": "write", "prompt": "Escreva duas frases simples em inglês sobre sua manhã."},
    ]),
    ("a2", "A2", "Na cidade", "Pedir e dar direções", [
        {"type": "choice", "prompt": "Qual pergunta pede a localização da biblioteca?",
         "options": ["Where is the library?", "When is lunch?", "Who is your teacher?"],
         "answers": ["Where is the library?"]},
        {"type": "type", "prompt": "Complete: Turn ___ at the corner. (à esquerda)",
         "answers": ["left"]},
        {"type": "listen", "prompt": "Ouça e escreva a frase.",
         "audio_text": "The station is near the park", "answers": ["The station is near the park"]},
        {"type": "choice", "prompt": "Qual expressão indica que algo fica em frente ao banco?",
         "options": ["opposite the bank", "inside the bank", "behind the bank"],
         "answers": ["opposite the bank"]},
        {"type": "speak", "prompt": "Em inglês, peça direções para um lugar da sua cidade."},
        {"type": "write", "prompt": "Dê em inglês duas instruções para chegar a um lugar conhecido."},
    ]),
    ("b1", "B1", "Trabalho em equipe", "Resolver um imprevisto", [
        {"type": "choice", "prompt": "Qual frase sugere uma solução para um prazo apertado?",
         "options": ["We could divide the tasks.", "The deadline was yesterday.", "I enjoy this song."],
         "answers": ["We could divide the tasks."]},
        {"type": "type", "prompt": "Complete: If we start now, we ___ finish on time. (podemos)",
         "answers": ["can", "could", "may"]},
        {"type": "listen", "prompt": "Ouça e escreva a frase.",
         "audio_text": "Let's find another way", "answers": ["Let's find another way"]},
        {"type": "choice", "prompt": "Qual frase pede esclarecimento educadamente?",
         "options": ["Could you explain the problem?", "The problem is blue.", "I explained it tomorrow."],
         "answers": ["Could you explain the problem?"]},
        {"type": "speak", "prompt": "Em inglês, explique um imprevisto e sugira uma solução."},
        {"type": "write", "prompt": "Escreva uma mensagem curta em inglês propondo como dividir tarefas de um projeto."},
    ]),
    ("b2", "B2", "Informação e decisões", "Comparar alternativas", [
        {"type": "choice", "prompt": "Qual frase apresenta uma comparação com ressalva?",
         "options": ["Option A is cheaper, although it takes longer.",
                     "Option A is a table.", "Option A happened next week."],
         "answers": ["Option A is cheaper, although it takes longer."]},
        {"type": "type", "prompt": "Complete: The first option is cheaper; ___, the second is faster. (no entanto)",
         "answers": ["however", "nevertheless"]},
        {"type": "listen", "prompt": "Ouça e escreva a frase.",
         "audio_text": "We should consider the long-term costs",
         "answers": ["We should consider the long-term costs"]},
        {"type": "choice", "prompt": "Qual expressão introduz uma consequência?",
         "options": ["As a result,", "For example,", "In contrast,"], "answers": ["As a result,"]},
        {"type": "speak", "prompt": "Compare em inglês duas maneiras de viajar, considerando custo e tempo."},
        {"type": "write", "prompt": "Recomende em inglês uma das duas opções de viagem e justifique sua escolha com uma ressalva."},
    ]),
    ("c1", "C1", "Decisões e evidências", "Avaliar uma proposta", [
        {"type": "choice", "prompt": "Qual frase expressa cautela sobre uma conclusão?",
         "options": ["The evidence suggests a benefit, but further research is needed.",
                     "The evidence guarantees every outcome.", "There is no need to examine the evidence."],
         "answers": ["The evidence suggests a benefit, but further research is needed."]},
        {"type": "type", "prompt": "Complete: The proposal is promising, ___ its impact remains uncertain. (embora)",
         "answers": ["although", "though"]},
        {"type": "listen", "prompt": "Ouça e escreva a frase.",
         "audio_text": "The evidence does not tell the whole story",
         "answers": ["The evidence does not tell the whole story"]},
        {"type": "choice", "prompt": "Qual expressão reconhece uma objeção antes de continuar o argumento?",
         "options": ["Granted,", "Consequently,", "For example,"], "answers": ["Granted,"]},
        {"type": "speak", "prompt": "Avalie em inglês uma proposta local, considerando benefícios, riscos e informações ausentes."},
        {"type": "write", "prompt": "Escreva em inglês uma recomendação cautelosa para uma proposta local, incluindo uma objeção e uma limitação das evidências."},
    ]),
]


def install():
    """Instala uma vez, sem alterar entidades ou progresso preexistentes."""
    with closing(db.get_connection()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        if conn.execute("SELECT 1 FROM career_content_packs WHERE id='original-levels-2'").fetchone():
            return False
        if not conn.execute("SELECT 1 FROM career_content_packs WHERE id='original-levels-1'").fetchone():
            return False
        for code, *_ in LESSONS:
            for table, entity_id in (("career_levels", f"original-2-{code}"),
                                     ("career_units", f"original-2-{code}-unit"),
                                     ("career_lessons", f"original-2-{code}-lesson")):
                if conn.execute(f"SELECT 1 FROM {table} WHERE id=?", (entity_id,)).fetchone():
                    return False
        position = conn.execute("SELECT COALESCE(MAX(position),0) FROM career_levels").fetchone()[0]
        for code, title, unit_title, lesson_title, activities in LESSONS:
            position += 1
            level_id, unit_id, lesson_id = f"original-2-{code}", f"original-2-{code}-unit", f"original-2-{code}-lesson"
            conn.execute("INSERT INTO career_levels(id,title,position) VALUES (?,?,?)", (level_id, title, position))
            conn.execute("INSERT INTO career_units(id,level_id,title,position) VALUES (?,?,?,1)", (unit_id, level_id, unit_title))
            conn.execute("INSERT INTO career_lessons(id,unit_id,title,position) VALUES (?,?,?,1)", (lesson_id, unit_id, lesson_title))
            revision = conn.execute(
                "INSERT INTO career_revisions(lesson_id,content_json,created_at) VALUES (?,?,?)",
                (lesson_id, json.dumps({"activities": activities}, ensure_ascii=False), db.utcnow_iso()),
            ).lastrowid
            career._content(conn, revision, lesson_id)
            conn.execute("UPDATE career_lessons SET published_revision_id=? WHERE id=?", (revision, lesson_id))
        conn.execute("INSERT INTO career_content_packs(id,installed_at) VALUES ('original-levels-2',?)", (db.utcnow_iso(),))
        return True
