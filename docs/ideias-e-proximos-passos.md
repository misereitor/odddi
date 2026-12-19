# Mia / ODDDI: ideias e próximos passos

_Anotado em 18/12/2026._

## Onde já estamos bem

- Loop de voz completo: ouvir, transcrever, pensar, falar e voltar a ouvir.
- Correção de repetição tolerante a gagueira, com um alvo por resposta.
- Persona debochada sem xingamento, com correção construtiva.
- Sessões, progresso, uso/custo e painel administrativo em `/admin`.

## O maior buraco hoje

A Mia ainda é uma **máquina de repetição**, não uma conversa. Ela manda repetir, corrige e manda repetir de novo. Falta ela reagir ao conteúdo, puxar assunto e fazer perguntas abertas.

## Prioridades (na minha ordem)

1. **Conversa direta antes de repetição**
   - Responder ao que o aluno disse, não só ao erro.
   - No máximo UMA correção por turno; o resto é conversa.
   - Exemplo: o aluno fala "I get dressed at 7" -> ela comenta a rotina, pergunta uma coisa e só corrige "get dressed" se necessário.
2. **Progressão de aulas**
   - Unidades curtas com objetivo claro.
   - Critério de domínio (ex.: 3 acertos em 4 tentativas, com e sem dica).
   - Revisão espaçada puxando o que errou antes.
3. **Modo de fala manual (pedido nesta conversa)**
   - Hoje o fim da fala depende do silêncio detectado (VAD), e ele às vezes corta antes ou ignora a fala.
   - Ter um seletor com: **Automático**, **Segurar e soltar**, **Clicar para falar / clicar para parar**.
   - O modo escolhido fica salvo e o botão grande fica visível na conversa.
4. **Persona configurável**
   - Leve / durão, com palavrão sempre opcional e desligado por padrão.
5. **Banco de bordões maior**
   - Várias zoeiras por situação para não repetir a mesma piada em turnos seguidos.
6. **Latência e custo visíveis**
   - Mostrar (ou registrar) quanto demorou o STT, o LLM e o TTS de cada turno.

## Detalhe do modo de fala manual

Comportamento proposto:

| Modo | O que acontece |
|---|---|
| Automático | Como hoje: detecta fala e silêncio. |
| Segurar e soltar | Aperta, fala, solta e envia. |
| Clicar para falar | Primeiro toque começa, segundo toque para e envia. |

Detalhes técnicos que importam:

- O mesmo botão serve aos três modos; o rótulo muda ("Segure para falar" / "Toque para falar" / "Toque para parar").
- Nos modos manuais, o VAD não pode competir com o botão: ou ele fica desligado, ou o botão tem prioridade.
- Cancelar deve descartar a gravação, não enviar.
- Gravação curta demais (menos de ~300 ms) avisa em vez de mandar áudio vazio.
- Acessibilidade: funcionar com tecla (espaço/enter) e mostrar estado gravando.

## Ideias de médio prazo

- Cenários de conversa (pedir comida, aeroporto, entrevista) com o vocabulário da unidade.
- Feedback de ritmo realmente útil: comparar palavras por segundo com uma faixa confortável e sugerir uma coisa só.
- Modo "só inglês" e modo "explica em português" por turno.
- Resumo do dia: o que aprendeu, o que errou, o que revisar amanhã.

## Critério de sucesso

O aluno termina uma sessão conversando por 2-3 minutos sobre um tema, com correções pontuais que não interrompem a conversa.
