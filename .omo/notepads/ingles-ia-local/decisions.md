# decisions — ingles-ia-local

## Todo 4 (2026-12-11)
- Erro de conexao/timeout do LLM no chat = 502 com detalhe PT-BR e NADA salvo (nem sessao nova orfa: a sessao so e criada apos resposta valida); JSON invalido persistente = fallback 200 texto puro. Nunca 500 por saida invalida.
- Retry de JSON invalido: instrucao de re-pedido entra como role `system` (nao `user`), p/ a ultima msg do aluno continuar sendo a real (importa p/ mocks e p/ leitura do historico).
- Sem placement, nivel default documentado = A1 (path e prompt); `level_suggestion` do LLM e validado mas NUNCA altera o nivel salvo sozinho — so placement ou PATCH manual mudam.
- Status da trilha sequencial pela ultima attempt por unidade (helper db.get_latest_attempts_by_unit); em_andamento so na primeira unidade nao-concluida.
- Formato SSE escolhido (plano nao fixa o envelope): `event: token` com data {"token": <palavra+espaco>} palavra a palavra + `event: done` com o payload final identico ao JSON nao-streaming.
