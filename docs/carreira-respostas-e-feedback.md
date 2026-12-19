# Carreira: respostas, dicas e explicações

Este documento define o padrão pedagógico para as atividades **estáticas**
da trilha e registra o comportamento implementado. A carreira é separada do
currículo e do plano legado descritos em `docs/curriculum.md`.

## Padrão para criar uma atividade

Antes de publicar uma atividade com resposta verificada:

1. Escreva uma pergunta clara e cadastre todas as respostas válidas
   conhecidas em `answers`. Em escolha, cada resposta deve estar em `options`.
2. Cadastre uma `hint` que ajude a pensar, sem entregar imediatamente o
   gabarito. Em escuta, confira também o texto do áudio em `audio_text`.
3. Cadastre uma `explanation` em português que explique o significado e o
   motivo da resposta, em vez de apenas repetir o gabarito.
4. Em escolha, cadastre `option_feedback` para **cada alternativa errada**,
   explicando seu significado e por que não atende à pergunta.
5. Teste acerto, cada erro, consulta de ajuda e repetição. Confira que a ajuda
   não conclui a atividade nem desbloqueia a próxima aula.

**Requisito de conteúdo, não validação automática:** o servidor exige perguntas
e respostas válidas, mas ainda não obriga o preenchimento de `hint`,
`explanation` ou feedback de todas as alternativas. Conteúdo administrativo
pode, portanto, ficar sem uma explicação personalizada. Revise cada publicação.

### Exemplo de escolha

```json
{
  "type": "choice",
  "prompt": "Qual saudação você usaria ao chegar?",
  "options": ["Hello", "Goodbye", "Tomorrow"],
  "answers": ["Hello"],
  "hint": "Pense em uma palavra usada ao encontrar alguém.",
  "explanation": "Hello significa olá e é uma saudação usada ao chegar.",
  "option_feedback": {
    "Goodbye": "Goodbye significa tchau e é usado ao se despedir.",
    "Tomorrow": "Tomorrow significa amanhã e indica um dia."
  }
}
```

### Exemplo de digitação ou escuta

```json
{
  "type": "listen",
  "prompt": "Ouça e escreva a frase em inglês.",
  "audio_text": "Nice to meet you",
  "answers": ["Nice to meet you"],
  "hint": "São quatro palavras; ouça a expressão de apresentação novamente.",
  "explanation": "Nice to meet you significa prazer em conhecer você."
}
```

Para digitação, use `"type": "type"` e não inclua `audio_text`. As respostas
alternativas aceitas devem aparecer em `answers`; não dependa de o aluno
adivinhar uma única formulação se outras forem igualmente corretas.
O campo `explanation` atual é compartilhado por todas as respostas aceitas
da atividade; escreva uma explicação que não contradiga nenhuma delas.

## Experiência do aluno

1. **Pergunta:** o aluno vê a atividade sem receber o gabarito no conteúdo
   inicial. Na escuta, pode ouvir novamente ou mais devagar.
2. **Erro:** a atividade permanece aberta. Uma dica aparece; em escolha, a
   alternativa errada pode receber uma explicação específica. Ao mudar a
   resposta, o feedback anterior é limpo.
3. **Ajuda opcional:** “Ver resposta e explicação” revela a primeira resposta
   cadastrada e a explicação disponível. Em escolha, digitação e escuta,
   “Onde estou errando?” usa o gabarito local para questões de escolha e
   respostas de uma palavra quando há explicação cadastrada; mostra as respostas
   aceitas e explica seu significado e uso, sem usar IA. Se não houver explicação
   cadastrada, ou se a resposta for mais complexa, envia pergunta, resposta e
   gabaritos ao provedor de IA configurado para explicar o erro e o motivo.
4. **Acerto:** quando há explicação disponível, ela aparece antes de continuar.
   A resposta certa avança a atividade; consultar ajuda, por si só, não avança.
5. **Repetição:** aulas concluídas podem ser refeitas; o progresso da repetição
   é separado da conclusão original, e as mesmas regras de ajuda se aplicam.

Exemplo: para `nici too mit you`, a análise pode mostrar `nici → nice`,
`too → to`, `mit → meet` e reconhecer `you`. Para essa expressão original,
há explicações específicas sobre `too`/`to` e a grafia de `meet`.

## Limites importantes

- A análise de respostas mais complexas ou sem explicação cadastrada usa IA e pode conter erros; ela não
  decide se a atividade está correta nem avança o progresso. Se a IA estiver
  indisponível, usa a explicação cadastrada quando existir ou uma comparação
  simples de palavras; a interface informa essa limitação. A análise local
  não envia dados ao provedor de IA.
- A correção compara respostas sem diferenciar maiúsculas de minúsculas e
  normaliza espaços; pontuação e grafia continuam relevantes. A comparação
  por palavras pode ser menos precisa para frases reordenadas ou erros complexos.
- `write` registra a escrita livre e solicita orientação ao modelo de IA
  configurado. `speak` registra a transcrição e solicita orientação sobre o
  texto reconhecido, não sobre pronúncia, sotaque ou fluência. A pergunta e o
  texto são enviados ao provedor de IA configurado, que pode ser externo.
  A orientação pode conter erros; se estiver indisponível, a interface
  informa isso sem inventar correção. A prática ainda assim é registrada.
- Na fala, a transcrição e a orientação aparecem antes de avançar. O aluno pode
  gravar novamente ou confirmar e continuar; só a confirmação salva a prática e
  avança. A transcrição não comprova erro de pronúncia. Na escrita, o progresso é
  salvo antes da orientação. As orientações não são recuperadas após recarregar.
- Na fala, “Ver exemplo de resposta” gera sob demanda uma sugestão de IA para a
  atividade, sem usar a transcrição do aluno. O exemplo é compartilhado para a
  mesma versão e pode conter erros; outras respostas podem ser válidas. O áudio
  do exemplo é gerado na primeira reprodução e preservado para reutilização.
- Na publicação administrativa, o áudio de cada atividade de escuta é gerado e
  salvo fora do cache descartável, no diretório `CAREER_AUDIO_DIR` (por padrão,
  `career-audio` ao lado do banco). Se a geração falhar, a versão não é
  publicada. Aulas publicadas antes desse recurso usam o TTS existente até que
  seus áudios sejam preparados. O diretório de áudios deve entrar no backup.
- Para conteúdo original, há dicas e explicações predefinidas em
  `app/career_guidance.py`. Elas são aplicadas somente quando a assinatura da
  atividade corresponde à original; uma edição administrativa pode exigir
  novos textos personalizados. Sem explicação cadastrada ou correspondente,
  não há garantia de explicação após o acerto.
- Ao pedir a solução, a primeira resposta de `answers` é mostrada. O diagnóstico
  escolhe uma resposta próxima da tentativa; em caso de empate, pode escolher
  a primeira. Isso não invalida outras respostas cadastradas.

## Onde manter e verificar

- Conteúdo original: `app/career_pilot.py`, `app/career_expansion.py` e
  `app/career_sequence.py`. No painel administrativo, edite o JSON da
  revisão da aula e publique a revisão desejada; alterações não devem
  sobrescrever progresso ou revisões já utilizadas pelos alunos.
- Orientações originais e prioridade do feedback: `app/career_guidance.py`.
  Para escolha, o feedback específico cadastrado tem prioridade; depois vem
  o específico original, a dica cadastrada e, por fim, uma dica genérica.
  Para digitação/escuta, a dica cadastrada tem prioridade sobre a genérica.
- Comparação palavra por palavra: `app/career_diagnosis.py`. Rotas, validação,
  controle de acesso, sequência e progresso: `app/career.py`. Interface:
  `app/static/career.js`.
- Orientação de escrita e fala transcrita: `app/career_practice_feedback.py`.
- Verificação: `python -m pytest -q tests/test_career.py
  tests/test_career_admin.py tests/test_career_frontend.py
  tests/test_erros_aluno.py`.

O conteúdo deve ser original ou utilizado com autorização. Não copie trechos
protegidos de livros ou apostilas apenas por servirem como referência.
