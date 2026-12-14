# todo 10 — prompt com goal, meta e família-alvo + parse tolerante — CONCLUÍDO

## Conflitos de nome resolvidos (documentados no relatório)
- Briefing pede `tests/test_tutor_prompt_v2.py`; parent pede `tests/test_prompt_goal.py`.
  → CRIEI OS DOIS: `test_prompt_goal.py` = implementação real (24 testes);
  `test_tutor_prompt_v2.py` = alias que reexporta os mesmos testes/fixtures.
- Parent: "correction sem explanation_pt é DESCARTADA"; Briefing AC (5): "parse OK,
  explanation_pt preenchido pelo fallback". → SIGUI O BRIEFING (o AC é o gate
  executável e o mais específico). A correção é MANTIDA com a explicação de
  fallback derivada da família ativa. Registrado no relatório final.

## O que foi implementado (app/tutor.py)
- `parse_tutor_payload(raw, family=None)` — REGRA NORMATIVA: só a AUSÊNCIA de
  `reply_en`/`reply_pt` derruba o payload. `correction` não-dict / `corrected`
  vazio → DESCARTADA (reply preservada); `correction` sem `explanation_pt` →
  MANTIDA com explicação de fallback da família; `family` validado contra
  `errors.ERROR_FAMILIES`; `rung_achieved` só vale em `0..LADDER_MAX_RUNG`.
- `call_tutor_llm(messages, family=None)` — fallback AMIGÁVEL
  (`FALLBACK_AMIGAVEL`), NUNCA o JSON cru. Retry preservado (1 retry).
- `build_system_prompt(..., goal, meta_dia_min, family, step_id)`:
  - `goal` → chave de `plan.GOAL_TASK_AFFINITY` (nulo/vazio/inválido →
    `plan.GOAL_SEM_AFINIDADE`) + `GOAL_PROMPT_EN` (ênfase por objetivo);
  - `meta_dia_min` → orçamento de tempo (default `db.META_DIA_MIN_DEFAULT`);
  - conteúdo curado via `curriculum.content_for_prompt`, teto 8 vocab /
    3 frases / 2 tópicos, ordenado por relevância ao passo ativo;
  - família-alvo → foco em UMA família + schema `correction.family` /
    `correction.rung_achieved`;
  - linha "a IA nunca dá nota".
- `SRS_LLM_NEW_VOCAB_CAP = 3` imposto em Python (parse + upsert).
- `level_suggestion_applied: False` explícito no body (fresh + dedupe).

## Reuso (nada reimplementado)
- `plan.GOAL_TASK_AFFINITY` / `plan.GOAL_SEM_AFINIDADE` (todo 4)
- `errors.ERROR_FAMILIES` / `errors.LADDER_MAX_RUNG` / `errors.session_family` (todo 6)
- `curriculum.content_for_prompt` / `curriculum.unit_steps` (todo 2)
- `db.META_DIA_MIN_DEFAULT` (todo 1)

## Arquivos tocados (3 commits)
- 4aa2beb — app/tutor.py, tests/test_tutor.py, tests/test_redesign6.py
- b7e138f — tests/test_prompt_goal.py, tests/test_tutor_prompt_v2.py
- 0b8a792 — .omo/evidence/plano-estudo-real/qa_task10.py + task-10-...txt

## Asserts trocados nos testes existentes (autorizados pelo briefing)
- `tests/test_tutor.py:169` → `body["reply_en"] == tutor.FALLBACK_AMIGAVEL`
  (+ `GARBAGE not in body["reply_en"]`)
- `tests/test_tutor.py:172` → `msgs[1]["text_en"] == tutor.FALLBACK_AMIGAVEL`
- `tests/test_redesign6.py:395` → `body["reply_en"] == tutor.FALLBACK_AMIGAVEL`
  (+ `GARBAGE not in body["reply_en"]`)
Preservados: `status_code == 200`, `request_count == 2`, `correction is None`,
`new_vocab == []`, `reply_pt is None`, `phrase_en is None`.

## Verificação
- `pytest -q tests/test_prompt_goal.py` → 24 passed
- `pytest -q tests/test_tutor_prompt_v2.py` → 24 passed
- `pytest -q tests/test_tutor.py tests/test_redesign6.py` → 41 passed
- `pytest -q` (suíte completa) → 707 passed (4 execuções verdes)
- 2 `-k` do briefing → 5 passed / 4 passed
- `pyflakes app/tutor.py tests/test_prompt_goal.py` → exit 0
- Manual-QA: 52 verificações, 0 falhas

## Cleanup
- QA rodou com `DB_PATH` temporário (`/tmp/qa-task10-*/qa.db`), removido no fim.
- Run root `/tmp/opencode/task10` removido.
- Nenhum container/porta de produção tocado (só leitura).
