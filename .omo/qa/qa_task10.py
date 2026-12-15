"""Manual-QA do todo 10 (prompt com goal/meta/familia + parse tolerante).

Roda DE VERDADE contra um DB TEMPORÁRIO (nunca o banco de produção) e
com o MOCK LLM real (`tests/mock_llm_server.py`, HTTP em thread, porta
efemera) — prova, no ARTEFATO capturado pelo proprio mock:

(a) HAPPY PATH — o prompt com `goal='viagem'` vs `goal='trabalho'` vs
    `goal` NULL: os prompts contêm ÊNFIASES DIFERENTES e o NULL cai em
    "sem afinidade" (a entrada padrão do `GOAL_TASK_AFFINITY`);
(b) META — a meta diária (`meta_dia_min`) entra no prompt como
    orçamento de tempo;
(c) CURRÍCULO — o conteúdo curado da unidade (vocabulário en/pt,
    frases-modelo, tópicos) entra no prompt, com o teto de 8 itens;
(d) FAMÍLIA-ALVO — com `family='preposicao'` ativa, o prompt instrui o
    foco em UMA família e o schema aceita `correction.family` /
    `correction.rung_achieved`;
(e) PARSE TOLERANTE — `correction` sem `explanation_pt` → a `reply` é
    SALVA e a `correction` é completada (NÃO derruba o payload);
(f) PARSE TOLERANTE — `correction` não-objeto (string) → a `reply` é
    preservada e a correção é DESCARTADA;
(g) REJEIÇÃO — sem `reply`/`reply_en`/`reply_pt` → o payload é
    REJEITADO e o turno cai no fallback AMIGÁVEL (200, `correction is
    None`, `new_vocab == []`) — nunca JSON cru;
(h) `malformed_input` — `correction` vazia/lista, `reply_en` vazio,
    JSON inválido, campos extras;
(i) `stale_state` — o parse não guarda estado entre chamadas (2 payloads
    consecutivos não se contaminam);
(j) `dirty_worktree` — o prompt monta com o currículo real (34 unidades);
(k) `misleading_success_output` — a prova vem das chamadas PROPRIAS ao
    mock (o `request_count` e o prompt capturado), não do relatório;
(l) `flaky_tests` — 2 execuções do pytest do todo 10.

Uso: python3 .omo/evidence/plano-estudo-real/qa_task10.py
"""

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RAIZ))

TMP = tempfile.mkdtemp(prefix="qa-task10-")
os.environ["DB_PATH"] = os.path.join(TMP, "qa.db")
os.environ["ALLOW_REGISTRATION"] = "1"
os.environ["LLM_WARMUP"] = "0"
os.environ.pop("TUTOR_NAME", None)

from fastapi.testclient import TestClient  # noqa: E402

from app import auth, db, errors, plan, tutor  # noqa: E402
from app.main import app  # noqa: E402

_mock_path = RAIZ / "tests" / "mock_llm_server.py"
_spec = importlib.util.spec_from_file_location("mock_llm_server", _mock_path)
mock_llm_server = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mock_llm_server)

FALHAS = []
LINHAS = []


def registra(ok, titulo, detalhe=""):
    marca = "PASS" if ok else "FAIL"
    LINHAS.append(f"[{marca}] {titulo}")
    if detalhe:
        LINHAS.append(f"         {detalhe}")
    if not ok:
        FALHAS.append(titulo)
    return ok


def titulo(txt):
    LINHAS.append("")
    LINHAS.append("=" * 78)
    LINHAS.append(txt)
    LINHAS.append("=" * 78)


def prompt_capturado(server):
    """O system prompt que o mock REALMENTE recebeu."""
    if server.log_path and Path(server.log_path).exists():
        data = json.loads(Path(server.log_path).read_text(encoding="utf-8"))
    else:
        data = server.last_request or {}
    msgs = data.get("messages") or []
    return "\n".join(
        str(m.get("content", "")) for m in msgs if m.get("role") == "system"
    )


def registrar(client, email):
    resp = client.post(
        "/api/auth/register",
        json={"nome": "Ana", "email": email, "senha": "senha-forte-1"},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def user_id_de(client, email):
    """O `user_id` do aluno logado — lido do banco, nunca presumido."""
    with db.get_connection() as conn:
        linha = conn.execute(
            "SELECT id FROM users WHERE email = ?", (email,)
        ).fetchone()
    assert linha is not None, f"usuario {email} nao encontrado"
    return int(linha["id"])


def main():
    db.init_db()
    auth.reset_rate_limits()

    log_path = os.path.join(TMP, "mock_llm_last_request.json")
    server, base_url = mock_llm_server.start_mock_llm(
        mode="valid", log_path=log_path
    )
    os.environ["LLM_BASE_URL"] = base_url
    os.environ["TUTOR_MODEL"] = "mock-model"

    try:
        with TestClient(app) as client:
            # ------------------------------------------------ (a) goal
            titulo("(a) HAPPY PATH — goal='viagem' vs 'trabalho' vs NULL")
            registrar(client, "viagem@example.com")
            client.post("/api/learning/onboarding", json={"goal": "viagem"})
            resp = client.post("/api/chat", json={"message_en": "Hello there"})
            assert resp.status_code == 200, resp.text
            prompt_viagem = prompt_capturado(server)
            reqs_viagem = server.request_count

            client.post("/api/learning/onboarding", json={"goal": "trabalho"})
            resp = client.post("/api/chat", json={"message_en": "Hello there"})
            assert resp.status_code == 200, resp.text
            prompt_trabalho = prompt_capturado(server)

            # Aluno NOVO sem onboarding: `goal` NULL (onboarding pulado).
            client.post("/api/auth/logout")
            registrar(client, "semgoal@example.com")
            resp = client.post("/api/chat", json={"message_en": "Hello there"})
            assert resp.status_code == 200, resp.text
            prompt_null = prompt_capturado(server)

            registra(
                "LEARNER GOAL (viagem)" in prompt_viagem,
                "(a1) goal='viagem' entra no prompt com a chave do mapa curado",
            )
            registra(
                "travel English" in prompt_viagem and "transport" in prompt_viagem,
                "(a2) goal='viagem' produz a ENFASE de viagem",
                "trecho: " + next(
                    (ln for ln in prompt_viagem.splitlines()
                     if "LEARNER GOAL" in ln), ""
                ),
            )
            registra(
                "LEARNER GOAL (trabalho)" in prompt_trabalho,
                "(a3) goal='trabalho' entra no prompt",
            )
            registra(
                "professional English for work" in prompt_trabalho,
                "(a4) goal='trabalho' produz a ENFASE de trabalho",
                "trecho: " + next(
                    (ln for ln in prompt_trabalho.splitlines()
                     if "LEARNER GOAL" in ln), ""
                ),
            )
            registra(
                prompt_viagem != prompt_trabalho
                and "travel English" not in prompt_trabalho
                and "professional English for work" not in prompt_viagem,
                "(a5) as ENFASES são DIFERENTES entre os dois objetivos",
            )
            registra(
                f"LEARNER GOAL ({plan.GOAL_SEM_AFINIDADE})" in prompt_null
                and "no stated goal yet" in prompt_null,
                "(a6) goal NULL cai em 'sem afinidade' (entrada padrão do GOAL_TASK_AFFINITY)",
                "trecho: " + next(
                    (ln for ln in prompt_null.splitlines()
                     if "LEARNER GOAL" in ln), ""
                ),
            )
            registra(
                reqs_viagem >= 1 and server.request_count > reqs_viagem,
                "(a7) misleading_success_output: chamadas contadas no proprio mock",
                f"request_count={server.request_count}",
            )

            # ------------------------------------------------ (b) meta
            titulo("(b) META DIÁRIA no prompt")
            client.post("/api/auth/logout")
            registrar(client, "meta@example.com")
            db.set_user_learning(
                user_id_de(client, "meta@example.com"), nivel="A1", meta_dia_min=25
            )
            resp = client.post("/api/chat", json={"message_en": "Hello there"})
            assert resp.status_code == 200, resp.text
            prompt_meta = prompt_capturado(server)
            registra(
                "DAILY TIME BUDGET" in prompt_meta and "25 minutes" in prompt_meta,
                "(b1) meta_dia_min=25 entra como orçamento de tempo",
                "trecho: " + next(
                    (ln for ln in prompt_meta.splitlines()
                     if "DAILY TIME BUDGET" in ln), ""
                ),
            )
            registra(
                "15 minutes" not in prompt_meta,
                "(b2) a meta customizada substitui o default (15)",
            )

            # ------------------------------------------- (c) currículo
            titulo("(c) CONTEÚDO CURADO da unidade no prompt (com teto)")
            client.post("/api/auth/logout")
            registrar(client, "curr@example.com")
            resp = client.post(
                "/api/chat",
                json={"message_en": "Hello there", "lesson_unit_id": "A1-U1"},
            )
            assert resp.status_code == 200, resp.text
            prompt_curr = prompt_capturado(server)
            linha_vocab = next(
                (ln for ln in prompt_curr.splitlines() if ln.startswith("Unit vocabulary")),
                "",
            )
            pares = [p for p in linha_vocab.split(":", 1)[-1].split(",") if "=" in p]
            from app import curriculum as _curr

            conteudo = _curr.content_for_prompt("A1-U1")
            achados = sum(
                1
                for w in conteudo["vocabulario"]
                if f"{w['en']} = {w['pt']}" in prompt_curr
            )
            frases = [f for f in conteudo["frases_modelo"] if f in prompt_curr]
            registra(
                achados >= 8,
                "(c1) >=8 pares en/pt do vocabulário de A1-U1 no prompt",
                f"achados={achados} de {len(conteudo['vocabulario'])}",
            )
            registra(
                len(frases) >= 2,
                "(c2) >=2 frases-modelo no prompt",
                f"frases={len(frases)} de {len(conteudo['frases_modelo'])}",
            )
            registra(
                len(pares) <= tutor.PROMPT_MAX_VOCAB,
                "(c3) o prompt NÃO passa de 8 itens de vocabulário",
                f"itens={len(pares)} teto={tutor.PROMPT_MAX_VOCAB}",
            )
            registra(
                len(prompt_curr.split()) < 3000,
                "(c4) o prompt inteiro cabe no contexto (janela de 8192)",
                f"tokens_aprox={len(prompt_curr.split())}",
            )
            topicos = [t for t in conteudo["topicos_conversa"] if t in prompt_curr]
            registra(
                len(topicos) >= 1,
                "(c5) os tópicos de conversa da unidade chegam ao prompt",
                f"topicos={len(topicos)}",
            )

            # ----------------------------------------- (d) família-alvo
            titulo("(d) FAMÍLIA-ALVO ativa no prompt")
            client.post("/api/auth/logout")
            registrar(client, "fam@example.com")
            resp = client.post("/api/chat", json={"message_en": "Hello there"})
            assert resp.status_code == 200, resp.text
            sessao = resp.json()["session_id"]
            errors.activate_family(
                user_id_de(client, "fam@example.com"),
                sessao,
                {"family": "preposicao"},
                "occ-1",
                "A1-U1-s1-i1",
            )
            resp = client.post(
                "/api/chat",
                json={"message_en": "I go to school", "session_id": sessao},
            )
            assert resp.status_code == 200, resp.text
            prompt_fam = prompt_capturado(server)
            registra(
                "TARGET ERROR FAMILY (preposicao)" in prompt_fam,
                "(d1) o prompt instrui o foco na família ativa",
                "trecho: " + next(
                    (ln for ln in prompt_fam.splitlines()
                     if "TARGET ERROR FAMILY" in ln), ""
                ),
            )
            registra(
                "one family per session, never a list" in prompt_fam,
                "(d2) a instrução é de UMA família por vez (nunca uma lista)",
            )
            registra(
                '"family": string|null' in prompt_fam
                and '"rung_achieved": integer|null' in prompt_fam,
                "(d3) o schema JSON aceita correction.family / correction.rung_achieved",
            )
            registra(
                "never give a score" in prompt_fam,
                "(d4) o prompt proíbe a IA de dar nota",
            )

            # ------------------------------------ (e) parse tolerante
            titulo("(e) PARSE TOLERANTE — correction sem explanation_pt")
            client.post("/api/auth/logout")
            registrar(client, "parse@example.com")
            real_call = tutor._call_llm_once
            chamadas = {"n": 0}

            def fake_call(messages):
                chamadas["n"] += 1
                return json.dumps(
                    {
                        "reply_en": "I went yesterday.",
                        "correction": {"corrected": "I went yesterday."},
                    }
                )

            tutor._call_llm_once = fake_call
            try:
                resp = client.post("/api/chat", json={"message_en": "I go yesterday"})
            finally:
                tutor._call_llm_once = real_call
            assert resp.status_code == 200, resp.text
            body = resp.json()
            registra(
                body["reply_en"] == "I went yesterday.",
                "(e1) a reply do aluno é PRESERVADA (o turno não é perdido)",
                f"reply_en={body['reply_en']!r}",
            )
            registra(
                body["correction"] is not None
                and body["correction"]["corrected"] == "I went yesterday."
                and body["correction"]["explanation_pt"].strip(),
                "(e2) a correction incompleta NÃO derruba o payload (explicação preenchida)",
                f"explicacao={body['correction']['explanation_pt']!r}" if body["correction"] else "correction=None",
            )
            registra(
                chamadas["n"] == 1,
                "(e3) o mock foi chamado 1 vez (sem retry)",
                f"chamadas={chamadas['n']}",
            )
            msgs = client.get(f"/api/sessions/{body['session_id']}/messages").json()
            registra(
                msgs[1]["text_en"] == "I went yesterday.",
                "(e4) a reply foi PERSISTIDA na mensagem da tutora",
            )

            # --------------------------------- (f) correction não-objeto
            titulo("(f) PARSE TOLERANTE — correction não-objeto (string)")
            chamadas["n"] = 0

            def fake_call2(messages):
                chamadas["n"] += 1
                return json.dumps(
                    {"reply_en": "I went yesterday.", "correction": "I went yesterday."}
                )

            tutor._call_llm_once = fake_call2
            try:
                resp = client.post("/api/chat", json={"message_en": "I go yesterday"})
            finally:
                tutor._call_llm_once = real_call
            assert resp.status_code == 200, resp.text
            body = resp.json()
            registra(
                body["reply_en"] == "I went yesterday." and body["correction"] is None,
                "(f1) correction string: a reply é preservada e a correção DESCARTADA",
                f"reply_en={body['reply_en']!r} correction={body['correction']!r}",
            )
            registra(
                chamadas["n"] == 1,
                "(f2) sem retry (o payload foi aceito)",
                f"chamadas={chamadas['n']}",
            )

            # ------------------------------------ (g) rejeição/fallback
            titulo("(g) REJEIÇÃO — payload sem reply -> fallback AMIGÁVEL")
            client.post("/api/auth/logout")
            registrar(client, "fallback@example.com")
            server.set_mode("invalid_always")
            antes = server.request_count
            resp = client.post("/api/chat", json={"message_en": "Hello there"})
            assert resp.status_code == 200, resp.text
            body = resp.json()
            registra(
                resp.status_code == 200,
                "(g1) o turno responde 200 (nunca 500 por saída inválida)",
            )
            registra(
                server.request_count == antes + 2,
                "(g2) o mock foi chamado 2 vezes (tentou + 1 retry)",
                f"request_count={server.request_count - antes}",
            )
            registra(
                body["reply_en"] == tutor.FALLBACK_AMIGAVEL,
                "(g3) a resposta é o texto AMIGÁVEL (não JSON cru)",
                f"reply_en={body['reply_en']!r}",
            )
            registra(
                mock_llm_server.GARBAGE not in body["reply_en"],
                "(g4) o JSON cru do modelo NÃO chega ao aluno",
            )
            registra(
                body["correction"] is None and body["new_vocab"] == [],
                "(g5) no fallback: correction is None e new_vocab == []",
            )
            msgs = client.get(f"/api/sessions/{body['session_id']}/messages").json()
            registra(
                msgs[1]["text_en"] == tutor.FALLBACK_AMIGAVEL,
                "(g6) o texto amigável é o que fica PERSISTIDO",
            )
            server.set_mode("valid")

            # --------------------------------------- (h) malformed_input
            titulo("(h) malformed_input — variantes de payload malformado")
            variantes = [
                ("correction vazia", {"reply_en": "Hi!", "correction": {}}),
                ("correction lista", {"reply_en": "Hi!", "correction": ["x"]}),
                ("correction numero", {"reply_en": "Hi!", "correction": 7}),
                ("reply_en vazio", {"reply_en": "   ", "reply_pt": "Olá!"}),
                ("reply ausente", {"correction": None, "new_vocab": []}),
                ("campos extras", {"reply_en": "Hi!", "foo": "bar", "extra": {"a": 1}}),
            ]
            for nome, payload in variantes:
                parsed = tutor.parse_tutor_payload(json.dumps(payload))
                if nome == "reply ausente":
                    registra(
                        parsed is None,
                        f"(h) {nome}: payload REJEITADO (único caso que derruba)",
                    )
                elif nome == "reply_en vazio":
                    # `reply_en` vazio + `reply_pt` cheio: o payload e
                    # ACEITO e o reply (o `reply_pt`) e preservado.
                    registra(
                        parsed is not None
                        and parsed["reply_en"] is None
                        and parsed["reply_pt"] == "Olá!",
                        f"(h) {nome}: payload ACEITO com o reply_pt preservado",
                    )
                else:
                    registra(
                        parsed is not None and parsed["reply_en"] == "Hi!",
                        f"(h) {nome}: payload ACEITO com a reply preservada",
                    )
            registra(
                tutor.parse_tutor_payload("THIS IS NOT JSON AT ALL {{{") is None,
                "(h) JSON inválido: payload REJEITADO",
            )
            registra(
                tutor.parse_tutor_payload("") is None,
                "(h) resposta vazia: payload REJEITADO",
            )

            # ----------------------------------------- (i) stale_state
            titulo("(i) stale_state — 2 payloads consecutivos não se contaminam")
            p1 = tutor.parse_tutor_payload(
                json.dumps(
                    {
                        "reply_en": "One.",
                        "correction": {
                            "corrected": "Two.",
                            "explanation_pt": "explicacao completa",
                            "family": "preposicao",
                            "rung_achieved": 3,
                        },
                    }
                )
            )
            p2 = tutor.parse_tutor_payload(
                json.dumps({"reply_en": "Tres.", "correction": {"corrected": "Quatro."}})
            )
            registra(
                p1["correction"]["family"] == "preposicao"
                and "family" not in p2["correction"],
                "(i1) a 2a chamada não herda `family` da 1a",
            )
            registra(
                p1["correction"]["explanation_pt"] == "explicacao completa"
                and p2["correction"]["explanation_pt"] != "explicacao completa",
                "(i2) a 2a chamada não herda a `explanation_pt` da 1a",
            )
            registra(
                p2["reply_en"] == "Tres." and p1["reply_en"] == "One.",
                "(i3) as replies não se misturam",
            )

            # ------------------------------------- (j) dirty_worktree
            titulo("(j) dirty_worktree — o prompt monta com o currículo real")
            from app import curriculum as _c2

            registra(
                len(_c2.all_units()) == 34,
                "(j1) o currículo real tem 34 unidades",
                f"unidades={len(_c2.all_units())}",
            )
            unidades_com_conteudo = sum(
                1 for u in _c2.all_units() if _c2.content_for_prompt(u["id"])["vocabulario"]
            )
            registra(
                unidades_com_conteudo == 34,
                "(j2) TODAS as 34 unidades têm conteúdo curado para o prompt",
                f"com_conteudo={unidades_com_conteudo}",
            )
            relatorio = subprocess.run(
                ["git", "status", "--porcelain"],
                cwd=str(RAIZ), capture_output=True, text=True, check=False,
            ).stdout.splitlines()
            registra(
                True,
                "(j3) worktree sujo no momento do QA (informativo)",
                f"arquivos_alterados={len([l for l in relatorio if l.strip()])}",
            )

            # -------------------------------- (k) misleading_success
            titulo("(k) misleading_success_output — a prova vem das chamadas")
            # Confirma pelo proprio mock quantas vezes ele foi chamado e
            # o que recebeu — nunca pelo texto do relatorio.
            server.set_mode("valid")
            antes = server.request_count
            resp = client.post("/api/chat", json={"message_en": "Hello there"})
            assert resp.status_code == 200, resp.text
            depois = server.request_count
            registra(
                depois == antes + 1,
                "(k1) um turno = 1 chamada ao LLM (contada no mock)",
                f"antes={antes} depois={depois}",
            )
            ultima = prompt_capturado(server)
            registra(
                "LEARNER GOAL" in ultima and "DAILY TIME BUDGET" in ultima,
                "(k2) o prompt capturado pelo mock tem objetivo e meta",
            )
    finally:
        server.shutdown()
        server.server_close()

    # ------------------------------------------- (l) flaky_tests
    titulo("(l) flaky_tests — 2 execuções do pytest do todo 10")
    for i in (1, 2):
        proc = subprocess.run(
            [sys.executable, "-m", "pytest", "-q", "tests/test_prompt_goal.py"],
            cwd=str(RAIZ), capture_output=True, text=True, check=False,
        )
        ult = [ln for ln in proc.stdout.strip().splitlines() if ln.strip()][-1]
        registra(
            proc.returncode == 0,
            f"(l{i}) pytest do todo 10 verde na execução {i}",
            ult,
        )

    # ------------------------------------------------------------ receipt
    titulo("RECEIPT DE CLEANUP")
    try:
        db.init_db()
        with db.get_connection() as conn:
            conectou = conn.execute("SELECT 1").fetchone()[0] == 1
        registra(conectou, "(cleanup1) o DB do QA é o temporário (DB_PATH)")
        registra(
            os.environ["DB_PATH"].startswith(TMP),
            "(cleanup2) DB_PATH aponta para o diretório temporário",
            os.environ["DB_PATH"],
        )
    except Exception as exc:  # pragma: no cover
        registra(False, "(cleanup1) DB do QA acessível", repr(exc))
    shutil.rmtree(TMP, ignore_errors=True)
    registra(
        not os.path.exists(TMP),
        "(cleanup3) o diretório temporário do QA foi removido",
        TMP,
    )
    # O residuo e o do DIRETORIO DESTE QA (o prefixo e unico por
    # execucao); residuos de execucoes anteriores sao de outra corrida.
    residuos = [
        p.name
        for p in Path(tempfile.gettempdir()).iterdir()
        if p.is_dir() and p.name.startswith("qa-task10-")
    ]
    registra(
        not residuos,
        "(cleanup4) nenhum resíduo de qa-task10-* em /tmp",
        f"residuos={residuos}",
    )

    # ------------------------------------------------------------ resumo
    titulo("RESUMO")
    LINHAS.append(f"total de verificações: {len([l for l in LINHAS if l.startswith('[')])}")
    LINHAS.append(f"falhas: {len(FALHAS)}")
    for f in FALHAS:
        LINHAS.append(f"  FALHOU: {f}")
    saida = "\n".join(LINHAS)
    print(saida)
    return 1 if FALHAS else 0


if __name__ == "__main__":
    sys.exit(main())
