"""Explicações originais para as respostas do catálogo inicial."""

from functools import lru_cache

EXPLANATIONS = {
    "hello": "“Hello” significa “olá”. É uma saudação usada ao encontrar alguém.",
    "nice to meet you": "“Nice to meet you” significa “Prazer em conhecer você”. É usada quando conhecemos alguém. “Meet” significa conhecer ou encontrar; nesta expressão, refere-se ao primeiro encontro.",
    "what's your name?": "“What's your name?” significa “Qual é o seu nome?”. É uma maneira comum de perguntar o nome de alguém.",
    "i drink coffee in the morning.": "“I drink coffee in the morning” significa “Eu tomo café pela manhã”. “In the morning” indica o período da manhã.",
    "have": "Em “have breakfast”, “have” significa tomar ou fazer uma refeição. A expressão “have breakfast” significa tomar café da manhã.",
    "i wake up at seven": "“I wake up at seven” significa “Eu acordo às sete”. “Wake up” significa acordar; “at” introduz a hora.",
    "morning": "“Morning” significa manhã. “Evening” é o começo da noite e “night” é a noite.",
    "would you like to visit the park?": "“Would you like to visit the park?” significa “Você gostaria de visitar o parque?”. “Would you like” é uma forma educada de fazer um convite.",
    "let's meet on saturday": "“Let's meet on Saturday” significa “Vamos nos encontrar no sábado”. “Let's” propõe uma atividade em conjunto.",
    "where is the library?": "“Where is the library?” significa “Onde fica a biblioteca?”. “Where” pergunta por um lugar.",
    "left": "“Left” significa esquerda. “Turn left” significa vire à esquerda.",
    "the station is near the park": "“The station is near the park” significa “A estação fica perto do parque”. “Near” indica proximidade.",
    "opposite the bank": "“Opposite the bank” significa “em frente ao banco”. Indica uma posição do outro lado.",
    "i learned to cook last year.": "“I learned to cook last year” significa “Aprendi a cozinhar no ano passado”. “Learned” indica passado.",
    "learned": "“Learned” é uma forma do passado de “learn” (aprender). “Learnt” também é aceita.",
    "we could divide the tasks.": "“We could divide the tasks” significa “Poderíamos dividir as tarefas”. “Could” apresenta uma sugestão.",
    "can": "“Can” indica possibilidade ou capacidade. Na frase, apresenta uma possibilidade de terminar no prazo.",
    "let's find another way": "“Let's find another way” significa “Vamos encontrar outra maneira”. “Let's” introduz uma sugestão conjunta.",
    "could you explain the problem?": "“Could you explain the problem?” significa “Você poderia explicar o problema?”. “Could you” torna o pedido mais educado.",
    "in my view,": "“In my view” significa “na minha opinião”. Introduz um ponto de vista pessoal.",
    "there are advantages and disadvantages": "“There are advantages and disadvantages” significa “Há vantagens e desvantagens”. “There are” apresenta algo no plural.",
    "option a is cheaper, although it takes longer.": "“A opção A é mais barata, embora demore mais.” “Although” introduz um contraste ou ressalva.",
    "however": "“However” significa “no entanto” e introduz um contraste com a ideia anterior.",
    "we should consider the long-term costs": "“We should consider the long-term costs” significa “Devemos considerar os custos de longo prazo”. “Should” expressa recomendação.",
    "as a result,": "“As a result” significa “como resultado” ou “consequentemente”. Introduz uma consequência.",
    "that said,": "“That said” pode ser traduzido como “dito isso”. Introduz uma ressalva ou uma perspectiva diferente.",
    "the evidence suggests a benefit, but further research is needed.": "“As evidências sugerem um benefício, mas são necessárias mais pesquisas.” A frase reconhece uma possibilidade sem afirmar certeza.",
    "although": "“Although” significa “embora”. Introduz uma ideia que contrasta com a oração principal.",
    "the evidence does not tell the whole story": "“The evidence does not tell the whole story” significa “As evidências não contam toda a história”. Aponta para possíveis limites dos dados disponíveis.",
    "granted,": "“Granted” pode significar “é verdade que” nesse contexto. Reconhece uma objeção antes de prosseguir.",
    "the pattern is suggestive, but it does not establish causation.": "“O padrão é sugestivo, mas não estabelece causalidade.” Uma associação, por si só, não prova que uma coisa causou a outra.",
    "yet": "“Yet” pode significar “ainda assim” ou “no entanto”. Aqui, introduz um contraste com os resultados encorajadores.",
    "a plausible explanation is not necessarily the only one": "“Uma explicação plausível não é necessariamente a única.” A frase distingue uma possibilidade convincente de uma conclusão exclusiva.",
    "admittedly, the approach has limitations; even so, it is worth considering.": "“É verdade que a abordagem tem limitações; ainda assim, vale a pena considerá-la.” A frase reconhece uma ressalva sem abandonar a conclusão.",
}

# Comentários para as alternativas incorretas do catálogo original.
DISTRACTOR_FEEDBACK = {
    "Goodbye": "“Goodbye” significa “Tchau” ou “Adeus”; é usado ao se despedir, não ao chegar.",
    "Tomorrow": "“Tomorrow” significa “amanhã”; indica um dia, não é uma saudação.",
    "Where is the book?": "“Where is the book?” significa “Onde está o livro?”. A pergunta procura um objeto, não o nome de alguém.",
    "Good night.": "“Good night” significa “Boa noite”, geralmente usado ao se despedir ou antes de dormir; não pergunta o nome de alguém.",
    "I visited the park yesterday.": "“I visited the park yesterday” significa “Visitei o parque ontem”. A frase conta algo passado, não faz um convite.",
    "The park is green.": "“The park is green” significa “O parque é verde”. A frase descreve o parque, não faz um convite.",
    "I will learn to cook.": "“I will learn to cook” significa “Vou aprender a cozinhar”. “Will” indica futuro, não uma experiência passada.",
    "I learn every day.": "“I learn every day” significa “Aprendo todos os dias”. A frase descreve um hábito, não uma experiência passada.",
    "Last Tuesday,": "“Last Tuesday” significa “na última terça-feira”. A expressão indica tempo, não uma opinião.",
    "At the station,": "“At the station” significa “na estação”. A expressão indica lugar, não uma opinião.",
    "For instance,": "“For instance” significa “por exemplo”. Introduz um exemplo, não uma ressalva.",
    "In addition,": "“In addition” significa “além disso”. Acrescenta uma ideia, não introduz uma ressalva.",
    "I sleep at school.": "“I sleep at school” significa “Eu durmo na escola”. Não fala sobre tomar café pela manhã.",
    "I read at night.": "“I read at night” significa “Eu leio à noite”. Não fala sobre tomar café pela manhã.",
    "evening": "“Evening” refere-se ao começo da noite, não à manhã.",
    "night": "“Night” significa “noite”, não “manhã”.",
    "When is lunch?": "“When is lunch?” significa “Quando é o almoço?”. Pergunta sobre horário, não sobre a localização da biblioteca.",
    "Who is your teacher?": "“Who is your teacher?” significa “Quem é seu professor ou sua professora?”. Pergunta sobre uma pessoa, não sobre um lugar.",
    "inside the bank": "“Inside the bank” significa “dentro do banco”, não “em frente ao banco”.",
    "behind the bank": "“Behind the bank” significa “atrás do banco”, não “em frente ao banco”.",
    "The deadline was yesterday.": "“The deadline was yesterday” significa “O prazo terminou ontem”. Aponta o prazo, mas não sugere uma solução.",
    "I enjoy this song.": "“I enjoy this song” significa “Eu gosto desta música”. A frase não apresenta uma solução para o prazo.",
    "The problem is blue.": "“The problem is blue” significa literalmente “O problema é azul”. Não pede esclarecimento sobre o problema.",
    "I explained it tomorrow.": "A frase combina “explained” (passado) com “tomorrow” (amanhã), o que produz uma combinação inconsistente. Também não é um pedido de esclarecimento.",
    "Option A is a table.": "“Option A is a table” significa “A opção A é uma mesa”. Não compara alternativas nem apresenta uma ressalva.",
    "Option A happened next week.": "A frase combina “happened” (passado) com “next week” (próxima semana), o que produz uma combinação inconsistente. Ela não apresenta uma comparação.",
    "For example,": "“For example” significa “por exemplo”. Introduz um exemplo, não uma consequência.",
    "In contrast,": "“In contrast” significa “em contraste”. Apresenta uma diferença, não necessariamente uma consequência.",
    "The evidence guarantees every outcome.": "“As evidências garantem todos os resultados.” Essa afirmação expressa certeza, não cautela.",
    "There is no need to examine the evidence.": "“Não há necessidade de examinar as evidências.” A frase dispensa a análise, em vez de expressar cautela sobre uma conclusão.",
    "Consequently,": "“Consequently” significa “consequentemente”. Introduz uma consequência, não o reconhecimento de uma objeção.",
    "The pattern proves causation in every case.": "“O padrão prova causalidade em todos os casos.” A frase afirma causalidade, em vez de distinguir associação de causa.",
    "The pattern makes evidence unnecessary.": "“O padrão torna as evidências desnecessárias.” A frase dispensa evidências, em vez de distinguir associação de causa.",
    "The approach has limitations, therefore every alternative is identical.": "“A abordagem tem limitações, portanto todas as alternativas são idênticas.” A conclusão não decorre necessariamente da ressalva e não mantém a tese proposta.",
    "The approach is the only conceivable option.": "“A abordagem é a única opção imaginável.” A frase não reconhece uma limitação nem apresenta uma concessão.",
}

CONTEXT_FEEDBACK = {
    ("Qual expressão reconhece uma objeção antes de continuar o argumento?", "For example,"):
        "“For example” significa “por exemplo”. Introduz um exemplo, mas não reconhece uma objeção.",
}


def _signature(activity):
    return (activity.get("type"), activity.get("prompt"), tuple(activity.get("answers", [])),
            tuple(activity.get("options", [])), activity.get("audio_text"))


@lru_cache(maxsize=1)
def _original_activities():
    # Importação tardia evita dependência circular com o instalador das aulas.
    from app import career_expansion, career_pilot, career_sequence

    groups = ([lesson[2] for lesson in career_pilot.LESSONS]
              + [lesson[4] for lesson in career_pilot.NEXT_LEVELS]
              + [lesson[4] for lesson in career_expansion.LESSONS]
              + [career_sequence.C2_ACTIVITIES])
    return {_signature(activity) for group in groups for activity in group}


def explanation(activity):
    custom = activity.get("explanation")
    if isinstance(custom, str) and custom.strip():
        return custom.strip()
    answers = activity.get("answers", [])
    if answers and _signature(activity) in _original_activities():
        return EXPLANATIONS.get(answers[0].strip().casefold())
    return None


def hint(activity, answer):
    custom = activity.get("hint")
    if activity["type"] == "choice":
        custom_options = activity.get("option_feedback", {})
        if isinstance(custom_options, dict):
            for option, message in custom_options.items():
                if option.casefold().strip() == answer.casefold().strip() and isinstance(message, str) and message.strip():
                    return message.strip()
        if _signature(activity) in _original_activities():
            for option in activity["options"]:
                if option.casefold().strip() == answer.casefold().strip() and option in DISTRACTOR_FEEDBACK:
                    return CONTEXT_FEEDBACK.get((activity["prompt"], option), DISTRACTOR_FEEDBACK[option])
        if isinstance(custom, str) and custom.strip():
            return custom.strip()
        return "Releia a pergunta e compare o significado de cada opção. Você também pode consultar a resposta."
    if isinstance(custom, str) and custom.strip():
        return custom.strip()
    expected = activity["answers"][0].split()
    typed = answer.strip().split()
    if len(expected) == len(typed):
        for index, (wanted, actual) in enumerate(zip(expected, typed), 1):
            if wanted.casefold().strip(".,!?") != actual.casefold().strip(".,!?"):
                extra = " Ouça novamente se precisar." if activity["type"] == "listen" else ""
                return f"Confira a escrita da palavra {index} de {len(expected)}.{extra}"
    if len(expected) == 1:
        return f"A resposta começa com a letra “{expected[0][0].upper()}”. Confira a escrita."
    extra = " Ouça novamente e tente identificar cada uma." if activity["type"] == "listen" else " Confira cada uma."
    return f"A resposta tem {len(expected)} palavras.{extra}"
