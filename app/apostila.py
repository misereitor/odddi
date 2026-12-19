"""Currículo em módulos curtos, na ordem do "Master English Fast".

Cada módulo é uma unidade de TEORIA + PRÁTICA:
- teoria: o que a Mia explica em português, em frases curtas;
- regras: a regra objetiva que o aluno precisa lembrar;
- exemplos: par inglês -> português;
- dicas: pegadinhas de som/uso;
- pratica: exercícios curtos com resposta esperada;
- falas: o que a Mia fala ao abrir o módulo.

O progresso do aluno NÃO mora aqui: este arquivo é a fonte do conteúdo.
O nível começa em 1 e cada nível agrupa 4 módulos (NIVEL_MODULOS).
"""

from dataclasses import dataclass, field


NIVEL_MODULOS = 4


@dataclass(frozen=True)
class Pratica:
    tipo: str  # "completar" | "escolher" | "falar"
    enunciado: str
    resposta: str
    dica: str = ""


@dataclass(frozen=True)
class Modulo:
    id: str
    titulo: str
    tema: str
    objetivo: str
    teoria: tuple[str, ...]
    regras: tuple[str, ...]
    exemplos: tuple[tuple[str, str], ...]
    dicas: tuple[str, ...] = ()
    pratica: tuple[Pratica, ...] = ()
    falas: tuple[str, ...] = field(default_factory=tuple)

    @property
    def nivel(self) -> int:
        return nivel_do_modulo(self.id)


def nivel_do_modulo(identificador: str) -> int:
    """Nível 1 agrupa os 4 primeiros módulos, nível 2 os 4 seguintes..."""
    return (int(identificador) - 1) // NIVEL_MODULOS + 1


# ---------------------------------------------------------------------------
# Mapa do curso: os 32 módulos do Master English Fast, na ordem da apostila.
# Só o módulo 1 está autorado por inteiro; os demais entram no MODULOS aos poucos.
# ---------------------------------------------------------------------------
MAPA: tuple[tuple[str, str], ...] = (
    ("1", "Indefinite Articles"),
    ("2", 'Verbo "to be"'),
    ("3", "Demonstrative Pronouns"),
    ("4", "Definite Article"),
    ("5", "Plural Forms"),
    ("6", "Simple Present"),
    ("7", "Spelling Rules do Simple Present"),
    ("8", "Prepositions of Place: ON, IN, AT"),
    ("9", "Question Words: What, Where, Who, How Old"),
    ("10", "Describing People"),
    ("11", "Question Words: When, How, What time"),
    ("12", "Prepositions of Time: At, In, On"),
    ("13", "Answering Hours"),
    ("14", "Object Pronouns"),
    ("15", "Possessive Adjectives and Possessive Pronouns"),
    ("16", "Adverbs of Frequency"),
    ("17", "Imperatives"),
    ("18", "There is/are"),
    ("19", "Intensifiers"),
    ("20", "Present Continuous"),
    ("21", "Simple Past (Verb To Be)"),
    ("22", "Simple Past"),
    ("23", "Phrasal Verbs"),
    ("24", "Time Expressions: Present and Past"),
    ("25", "There was/were"),
    ("26", "Question Words in The Past"),
    ("27", "How Many/Much"),
    ("28", "Expressing Quantity"),
    ("29", "Because and Because Of"),
    ("30", "Past Continuous"),
    ("31", "Negative Questions"),
    ("32", "Possessive Nouns"),
)


MODULO_1 = Modulo(
    id="1",
    titulo="Indefinite Articles",
    tema="Artigos indefinidos A / AN",
    objetivo="Usar “a” ou “an” antes de uma pessoa ou coisa genérica no singular, ouvindo o SOM da primeira sílaba.",
    teoria=(
        "“A” e “an” são os artigos indefinidos: usamos no SINGULAR quando falamos de uma pessoa ou coisa genérica, sem apontar uma específica.",
        "Em português, os dois costumam virar “um/uma”. Em inglês, o que decide é o SOM da primeira sílaba, não a letra.",
    ),
    regras=(
        "Use “a” antes de palavra que começa com SOM de consoante: a car, a house, a university.",
        "Use “an” antes de palavra que começa com SOM de vogal: an apple, an hour, an umbrella.",
        "A regra é pelo SOM: “hour” começa com “h” mudo (som de vogal) → an hour; “university” começa com som de “iu” (consoante) → a university.",
    ),
    exemplos=(
        ("A car", "um carro"),
        ("An apple", "uma maçã"),
        ("A house", "uma casa"),
        ("An hour", "uma hora"),
        ("An umbrella", "um guarda-chuva"),
        ("A university", "uma universidade"),
    ),
    dicas=(
        "Palavras começadas por “h” ou “u” pedem atenção ao som, não à letra.",
        "Antes de adjetivo, olhe o som do adjetivo: a big apple (som de “b”), an old house (som de “o”).",
    ),
    pratica=(
        Pratica("completar", "I have ___ car.", "a", "“car” começa com som de consoante."),
        Pratica("completar", "She ate ___ apple.", "an", "“apple” começa com som de vogal."),
        Pratica("completar", "Wait ___ hour, please.", "an", "O “h” de “hour” é mudo: som de vogal."),
        Pratica("completar", "He studies at ___ university.", "a", "“university” começa com o som “iu” (consoante)."),
        Pratica("completar", "I need ___ umbrella.", "an", "“umbrella” começa com som de vogal."),
        Pratica("escolher", "___ honest person", "an", "O “h” de “honest” é mudo."),
        Pratica("falar", "Say out loud: “I bought an umbrella.”", "I bought an umbrella.", "Fale devagar e marque bem o “an”."),
    ),
    falas=(
        "Módulo 1: artigos indefinidos, “a” e “an”.",
        "A regra é uma só: o ouvido decide. Som de consoante pede “a”; som de vogal pede “an”.",
        "Vamos treinar com o seu dia: a car, an apple, an hour...",
    ),
)


MODULOS: dict[str, Modulo] = {MODULO_1.id: MODULO_1}


def modulo_por_id(identificador) -> Modulo | None:
    """Devolve o módulo autorado ou None (módulo planejado, ainda sem conteúdo)."""
    if identificador is None:
        return None
    return MODULOS.get(str(identificador).strip())


def titulo_do_modulo(identificador) -> str:
    modulo = modulo_por_id(identificador)
    if modulo:
        return modulo.titulo
    for mid, titulo in MAPA:
        if mid == str(identificador).strip():
            return titulo
    return ""


def prompt_do_modulo(identificador) -> str:
    """Texto curto para a Mia conduzir o módulo (teoria + regras + prática)."""
    modulo = modulo_por_id(identificador)
    if not modulo:
        return ""
    linhas = [
        f"MÓDULO {modulo.id} — {modulo.titulo} (nível {modulo.nivel})",
        f"Tema: {modulo.tema}. Objetivo: {modulo.objetivo}",
        "TEORIA (explique em PT-BR, curto, uma ideia por frase):",
    ]
    linhas += [f"- {t}" for t in modulo.teoria]
    linhas.append("REGRAS (diga a regra antes de cada exercício):")
    linhas += [f"- {r}" for r in modulo.regras]
    linhas.append("EXEMPLOS (fale em inglês e traduza):")
    linhas += [f"- {en} = {pt}" for en, pt in modulo.exemplos]
    if modulo.dicas:
        linhas.append("DICAS:")
        linhas += [f"- {d}" for d in modulo.dicas]
    if modulo.pratica:
        linhas.append("PRÁTICA (um exercício por vez, espere a resposta):")
        linhas += [f"- [{p.tipo}] {p.enunciado}" for p in modulo.pratica]
    return "\n".join(linhas)
