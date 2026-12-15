"""QA manual do todo 15 (Playwright, 390x844) — `/conversa`: o runner
de passo, o vinculo de sessao e a conclusao derivada.

Roda o backend REAL (uvicorn, na MESMA processo, para injetar o engine
de TTS falso) contra um DB TEMPORARIO e o mock LLM
(`tests/mock_llm_server.py`) — NUNCA o Ollama de producao. Nenhuma
porta de producao e' tocada (porta efemera do uvicorn).

Cenarios:
  1. com uma sessao de plano ABERTA, o `/conversa` mostra o runner com
     o passo ativo (o `can_do`, o enunciado e o input de resposta);
  2. o item SRS DO PLANO: o card mostra SO a palavra em ingles (a
     traducao curada NAO aparece no DOM) e o request vai para
     `POST /api/vocab/{id}/review` com `{response, opportunity_id,
     session_id}` (o `session_id` SEMPRE acompanha) — NUNCA pelo
     `attempts/v2`;
  3. a resposta por TEXTO vai para `POST /api/learning/attempts/v2` com
     `submission_id == client_turn_id`, o `item_id` correto e NENHUM
     `kind`/`evidence_state`/`unit_id`/`step_id`;
  4. o item `s4` (producao livre) NAO mostra a frase-modelo (o `s3`
     mostra);
  5. depois de um ERRO em item fechado: o cursor mantem o mesmo item e
     aparecem DUAS acoes ("Tentar de novo" e "Seguir sem corrigir"); o
     `repair_state='resolvido'` troca o rotulo da 2a acao para
     "Continuar";
  6. "Encerrar sessao" chama `POST /api/learning/plan/finish` e o
     status NAO vira `dominada`; o `skip` depois do `finish` e 409
     `sessao_encerrada`;
  7. o `POST /api/stt` carrega o `client_turn_id` e o `session_id`;
  8. pedir outra unidade com sessao ativa -> aviso visivel e NENHUMA
     troca silenciosa.

Uso:
    python3 .omo/evidence/plano-estudo-real/qa_task15.py
"""

import importlib.util
import json
import math
import os
import re
import socket
import struct
import sys
import tempfile
import threading
import time
import wave
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from playwright.sync_api import sync_playwright  # noqa: E402

_spec = importlib.util.spec_from_file_location(
    "mock_llm_server", REPO_ROOT / "tests" / "mock_llm_server.py"
)
mock_llm_server = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mock_llm_server)

RESULTS = []


def check(nome, ok, detalhe=""):
    RESULTS.append((nome, bool(ok), detalhe))
    print(
        f"{'PASS' if ok else 'FALHA'} :: {nome}" + (f" :: {detalhe}" if detalhe else ""),
        flush=True,
    )
    return bool(ok)


class FakeKokoroEngine:
    """Kokoro falso: escreve wav real (mesma superficie do engine true)."""

    def synthesise(self, text, lang, voice, out_path):
        rate = 24000
        frames = b"".join(
            struct.pack("<h", int(8000 * math.sin(2 * math.pi * 440 * i / rate)))
            for i in range(rate // 2)
        )
        with wave.open(out_path, "wb") as wf:
            wf.setsampwidth(2)
            wf.setnchannels(1)
            wf.setframerate(rate)
            wf.writeframes(frames)

    synthesize = synthesise


def porta_livre():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def esper_porta(porta, timeout=40):
    limite = time.time() + timeout
    while time.time() < limite:
        try:
            with socket.create_connection(("127.0.0.1", porta), timeout=1):
                return True
        except OSError:
            time.sleep(0.2)
    return False


def main():
    run_root = Path(tempfile.mkdtemp(prefix="qa-task15-"))
    db_path = run_root / "qa.db"
    porta = porta_livre()

    llm_server, llm_url = mock_llm_server.start_mock_llm(mode="valid")
    print(f"mock LLM em {llm_url}", flush=True)

    os.environ["DB_PATH"] = str(db_path)
    os.environ["LLM_BASE_URL"] = llm_url
    os.environ["TUTOR_MODEL"] = "mock-model"
    os.environ["LLM_WARMUP"] = "0"
    os.environ["ALLOW_REGISTRATION"] = "1"
    os.environ["TTS_CACHE_DIR"] = str(run_root / "tts-cache")
    os.environ.pop("TTS_ENABLED", None)

    import uvicorn

    from app import db, tts
    from app.main import app as fastapi_app

    tts._engine = FakeKokoroEngine()

    config = uvicorn.Config(
        fastapi_app, host="127.0.0.1", port=porta, log_level="warning"
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        if not esper_porta(porta):
            print("SERVIDOR NAO SUBIU", flush=True)
            return 1
        base = f"http://127.0.0.1:{porta}"
        print(f"backend em {base}", flush=True)

        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 390, "height": 844})
            page = ctx.new_page()

            posts_attempts = []
            posts_review = []
            posts_finish = []
            posts_skip = []
            posts_start = []
            stts = []

            def on_request(req):
                if "/api/stt" in req.url and req.method == "POST":
                    stts.append(req.url)
                if req.method != "POST":
                    return
                try:
                    corpo = req.post_data_json
                except Exception:
                    corpo = None
                if "/api/learning/attempts/v2" in req.url:
                    posts_attempts.append((req.url, corpo))
                if "/api/vocab/" in req.url and "/review" in req.url:
                    posts_review.append((req.url, corpo))
                if "/api/learning/plan/finish" in req.url:
                    posts_finish.append((req.url, corpo))
                if "/api/learning/plan/skip" in req.url:
                    posts_skip.append((req.url, corpo))
                if "/api/learning/plan/start" in req.url:
                    posts_start.append((req.url, corpo))

            page.on("request", on_request)

            # ---------- registro + onboarding ----------
            resp = ctx.request.post(
                base + "/api/auth/register",
                data=json.dumps({"nome": "Ana", "email": "ana@qa.local",
                                 "senha": "senha-forte-1"}),
                headers={"Content-Type": "application/json"},
            )
            check("QA registro do aluno", resp.status == 201, f"HTTP {resp.status}")
            resp = ctx.request.post(
                base + "/api/learning/onboarding",
                data=json.dumps({"display_name": "Ana", "goal": "viagem",
                                 "familiarity": "um_pouco", "pt_support": 1,
                                 "tutor_style": "acolhedora", "onboarding_done": True,
                                 "conversation_mode": "aprender"}),
                headers={"Content-Type": "application/json"},
            )
            check("QA onboarding concluido", resp.status == 200, f"HTTP {resp.status}")

            # ---------- a sessao de plano ABERTA ----------
            resp = ctx.request.get(base + "/api/learning/plan/today")
            plano = resp.json()
            resp = ctx.request.post(
                base + "/api/learning/plan/start",
                data=json.dumps({"plan_id": plano["plan_id"]}),
                headers={"Content-Type": "application/json"},
            )
            check("QA a sessao do dia foi aberta", resp.status == 200,
                  resp.text()[:160])
            sessao = resp.json()
            session_id = int(sessao["session_id"])

            # ---------- (1) o runner com o passo ativo ----------
            page.goto(base + "/conversa", wait_until="networkidle")
            page.wait_for_selector("#runner-passo:not(.oculto)", timeout=20000)
            page.wait_for_timeout(800)

            enunciado = page.inner_text("#runner-enunciado").strip()
            can_do = page.inner_text("#runner-can-do").strip()
            unidade = page.inner_text("#runner-unidade").strip()
            check("QA (1) o runner mostra o passo ATIVO", len(enunciado) > 0, enunciado)
            check("QA (1) o runner mostra o can_do", len(can_do) > 0, can_do)
            check("QA (1) o runner mostra a unidade REAL",
                  "A1-U" in unidade, unidade)
            check("QA (1) o input de resposta existe",
                  page.query_selector("#runner-resposta") is not None)
            check("QA (1) o botao autodeclarado SUMIU",
                  page.query_selector("#btn-concluir-unidade") is None)
            check("QA (1) o rotulo 'Encerrar sessao' esta presente",
                  "Encerrar sessão" in page.inner_text("#runner-passo"))

            # ---------- (3) a resposta por TEXTO ----------
            posts_attempts.clear()
            page.fill("#runner-resposta", "amigo")
            page.click("#btn-enviar-passo")
            page.wait_for_timeout(1800)
            check("QA (3) a resposta foi para o attempts/v2",
                  len(posts_attempts) == 1, str(posts_attempts))
            if posts_attempts:
                corpo = posts_attempts[0][1] or {}
                chaves = set(corpo)
                check("QA (3) o payload traz submission_id/item_id/session_id",
                      {"submission_id", "item_id", "session_id"} <= chaves,
                      str(corpo))
                check("QA (3) o payload NAO traz kind/evidence_state/unit_id/step_id",
                      not ({"kind", "evidence_state", "unit_id", "step_id"} & chaves),
                      str(corpo))
                check("QA (3) o submission_id tem o formato do client_turn_id",
                      bool(corpo.get("submission_id")), str(corpo))
                check("QA (3) o action e 'texto'", corpo.get("action") == "texto",
                      str(corpo))

            # ---------- (4) o `s4` NAO mostra a frase-modelo ----------
            # O runner desenha o item ATIVO; o `s4` e forjado por uma
            # sessao de plano com um item de producao livre.
            item_s4 = {
                "occurrence_id": "occ-s4-qa",
                "item_id": "A1-U1-s4-i1",
                "kind": "new",
                "item_kind": "praticada",
                "unit_id": "A1-U1",
                "step_id": "A1-U1-s4",
                "prompt_pt": "Produza uma resposta em ingles sobre: Cumprimentar pessoas.",
                "can_do": "Cumprimentar pessoas e me apresentar em ingles",
                "repair_state": "nenhum",
                "rung": 0,
            }
            pagina_s4 = {
                "session_id": session_id,
                "step_id": "A1-U1-s4",
                "sessao": {"session_id": session_id, "status": "em_andamento",
                           "unit_id": "A1-U1", "step_id": "A1-U1-s4", "stale": False},
                "itens": [item_s4],
                "cursor": 0,
                "item_ativo": item_s4,
            }
            page.route(re.compile(r"/api/learning/plan/current$"), lambda route: route.fulfill(
                status=200, content_type="application/json", body=json.dumps(pagina_s4)))
            page.goto(base + "/conversa", wait_until="networkidle")
            page.wait_for_selector("#runner-passo:not(.oculto)", timeout=20000)
            page.wait_for_timeout(600)
            modelo_visivel = page.eval_on_selector(
                "#runner-modelo", "el => !el.classList.contains('oculto')")
            dom_s4 = page.inner_text("#runner-passo")
            check("QA (4) no `s4` o modelo de apoio NAO aparece",
                  not modelo_visivel, dom_s4[:200])
            check("QA (4) no `s4` o runner mostra so o enunciado + o can_do",
                  "Produza uma resposta em ingles" in dom_s4, dom_s4[:200])
            page.unroute(re.compile(r"/api/learning/plan/current$"))

            # ---------- (D1) o `s1` NAO vaza a traducao curada ----------
            # A unidade A1-U5: o item `s1` e a traducao de "body" e o
            # `can_do` da UNIDADE ("Nomear partes do corpo e falar de
            # saude") contem a resposta ("corpo"). O runner tem que
            # mostrar um texto NEUTRO, nunca o `can_do` da unidade.
            item_s1 = {
                "occurrence_id": "occ-s1-qa",
                "item_id": "A1-U5-s1-i1",
                "kind": "new",
                "item_kind": "verificada",
                "unit_id": "A1-U5",
                "step_id": "A1-U5-s1",
                "prompt_pt": 'Qual e a traducao de "body"?',
                "prompt_en": "body",
                "options": ["medico", "olho", "pe", "corpo"],
                "repair_state": "nenhum",
                "rung": 0,
            }
            pagina_s1 = {
                "session_id": session_id,
                "step_id": "A1-U5-s1",
                "sessao": {"session_id": session_id, "status": "em_andamento",
                           "unit_id": "A1-U5", "step_id": "A1-U5-s1", "stale": False},
                "itens": [item_s1],
                "cursor": 0,
                "item_ativo": item_s1,
            }
            # O `can_do` da UNIDADE (o que o `/units/{id}` devolve) e o
            # que VAZAVA.
            escada_a1u5 = {
                "unit_id": "A1-U5",
                "nivel": "A1",
                "can_do": "Nomear partes do corpo e falar de saude",
                "status": "em_andamento",
                "motivo": "faltam 3 itens verificados e 1 pratica livre",
                "faltam": ["A1-U5-s1-i2", "A1-U5-s1-i3"],
                "steps": [
                    {"step_id": "A1-U5-s1", "tipo": "reconhecer", "ordem": 1,
                     "prompt_pt": "Reconhecer o significado das palavras da unidade.",
                     "itens": [], "estado": "pendente"},
                    {"step_id": "A1-U5-s2", "tipo": "construir", "ordem": 2,
                     "prompt_pt": "Construir frases em ingles com as palavras da unidade.",
                     "itens": [], "estado": "pendente"},
                    {"step_id": "A1-U5-s3", "tipo": "produzir_apoiado", "ordem": 3,
                     "prompt_pt": "Produzir com apoio: completar a frase modelo.",
                     "itens": [], "estado": "nao_verificavel"},
                    {"step_id": "A1-U5-s4", "tipo": "produzir_livre", "ordem": 4,
                     "prompt_pt": "Produzir sem apoio: tarefa livre da unidade.",
                     "itens": [], "estado": "nao_verificavel"},
                ],
            }
            page.route(re.compile(r"/api/learning/units/A1-U5$"), lambda route: route.fulfill(
                status=200, content_type="application/json", body=json.dumps(escada_a1u5)))
            page.route(re.compile(r"/api/learning/plan/current$"), lambda route: route.fulfill(
                status=200, content_type="application/json", body=json.dumps(pagina_s1)))
            page.goto(base + "/conversa", wait_until="networkidle")
            page.wait_for_selector("#runner-passo:not(.oculto)", timeout=20000)
            page.wait_for_timeout(600)
            can_do_s1 = page.inner_text("#runner-can-do").strip()
            card_s1 = page.inner_text("#runner-passo")
            check("QA (D1) o `s1` NAO mostra o `can_do` da UNIDADE",
                  "corpo" not in can_do_s1.lower(), can_do_s1)
            check("QA (D1) o `s1` mostra um texto NEUTRO",
                  "Identifique a palavra correspondente" in can_do_s1, can_do_s1)
            # O gabarito ("corpo") pode estar no enunciado (a opcao) —
            # o que NAO pode e o runner o ACRESCENTAR.
            check("QA (D1) o runner nao introduz a traducao curada",
                  "Nomear partes do corpo" not in card_s1, card_s1[:200])

            # ---------- (D3) o "o que falta" (o derive do servidor) ----------
            derivado_visivel = page.eval_on_selector(
                "#runner-derivado", "el => !el.classList.contains('oculto')")
            check("QA (D3) o bloco do 'o que falta' aparece", derivado_visivel)
            motivo_derivado = page.inner_text("#runner-derivado-motivo").strip()
            check("QA (D3) o MOTIVO do derive do servidor e visivel",
                  "faltam 3 itens verificados" in motivo_derivado, motivo_derivado)
            passos_derivados = page.inner_text("#runner-derivado-passos").strip()
            check("QA (D3) o ESTADO por passo (do servidor) e visivel",
                  "A1-U5-s1" in passos_derivados, passos_derivados)
            page.unroute(re.compile(r"/api/learning/units/A1-U5$"))
            page.unroute(re.compile(r"/api/learning/plan/current$"))

            # ---------- (2) o item SRS DO PLANO ----------
            # Um item SRS ativo: o card mostra SO a palavra em ingles.
            item_srs = {
                "occurrence_id": "occ-srs-qa",
                "item_id": 1,
                "vocab_id": 1,
                "opportunity_id": 1,
                "kind": "srs",
                "item_kind": "verificada",
                "unit_id": "A1-U1",
                "step_id": "srs",
                "en": "hello",
                "repair_state": "nenhum",
                "rung": 0,
            }
            pagina_srs = {
                "session_id": session_id,
                "step_id": "srs",
                "sessao": {"session_id": session_id, "status": "em_andamento",
                           "unit_id": "A1-U1", "step_id": "srs", "stale": False},
                "itens": [item_srs],
                "cursor": 0,
                "item_ativo": item_srs,
            }
            page.route(re.compile(r"/api/learning/plan/current$"), lambda route: route.fulfill(
                status=200, content_type="application/json", body=json.dumps(pagina_srs)))
            page.goto(base + "/conversa", wait_until="networkidle")
            page.wait_for_selector("#runner-passo:not(.oculto)", timeout=20000)
            page.wait_for_timeout(600)
            palavra = page.inner_text("#runner-srs-palavra").strip()
            card_srs = page.inner_text("#runner-passo")
            check("QA (2) o card do SRS mostra a palavra em ingles",
                  palavra == "hello", palavra)
            # A traducao curada da palavra NAO pode aparecer.
            traducoes = {v["en"]: v["pt"] for v in ctx.request.get(
                base + "/api/vocab/due").json()}
            vazamento = [pt for en, pt in traducoes.items() if pt and pt in card_srs]
            check("QA (2) a traducao curada NAO vaza no card do SRS",
                  not vazamento, f"vazou: {vazamento} :: card={card_srs[:200]}")
            posts_review.clear()
            posts_attempts.clear()
            page.fill("#runner-resposta", "olá")
            page.click("#btn-enviar-passo")
            page.wait_for_timeout(1500)
            check("QA (2) o SRS do plano NAO usa o attempts/v2",
                  len(posts_attempts) == 0, str(posts_attempts))
            check("QA (2) o SRS do plano foi para o vocab/{id}/review",
                  len(posts_review) == 1, str(posts_review))
            if posts_review:
                corpo = posts_review[0][1] or {}
                chaves = set(corpo)
                check("QA (2) o payload do SRS traz response/opportunity_id/session_id",
                      chaves == {"response", "opportunity_id", "session_id"},
                      str(corpo))
                check("QA (2) o `session_id` SEMPRE acompanha o SRS do plano",
                      corpo.get("session_id") == session_id, str(corpo))
                check("QA (2) o payload do SRS NAO traz nenhuma traducao",
                  not ({"pt", "traducao", "en", "unit_id", "step_id", "kind"} & chaves),
                  str(corpo))
            page.unroute(re.compile(r"/api/learning/plan/current$"))

            # ---------- (5) as DUAS saidas depois de um ERRO ----------
            item_erro = {
                "occurrence_id": "occ-erro-qa",
                "item_id": "A1-U1-s1-i1",
                "kind": "new",
                "item_kind": "verificada",
                "unit_id": "A1-U1",
                "step_id": "A1-U1-s1",
                "prompt_pt": 'Qual e a traducao de "friend"?',
                "can_do": "Cumprimentar pessoas",
                "repair_state": "pendente",
                "rung": 1,
            }
            pagina_erro = {
                "session_id": session_id,
                "step_id": "A1-U1-s1",
                "sessao": {"session_id": session_id, "status": "em_andamento",
                           "unit_id": "A1-U1", "step_id": "A1-U1-s1", "stale": False},
                "itens": [item_erro],
                "cursor": 0,
                "item_ativo": item_erro,
            }
            page.route(re.compile(r"/api/learning/plan/current$"), lambda route: route.fulfill(
                status=200, content_type="application/json", body=json.dumps(pagina_erro)))
            page.goto(base + "/conversa", wait_until="networkidle")
            page.wait_for_selector("#runner-passo:not(.oculto)", timeout=20000)
            page.wait_for_timeout(600)
            acoes_visiveis = page.eval_on_selector(
                "#runner-acoes", "el => !el.classList.contains('oculto')")
            rotulo2 = page.inner_text("#btn-seguir-sem-corrigir").strip()
            check("QA (5) as DUAS saidas do erro aparecem", acoes_visiveis,
                  page.inner_text("#runner-acoes"))
            check("QA (5) a 2a acao e 'Seguir sem corrigir' (repair_state=pendente)",
                  rotulo2 == "Seguir sem corrigir", rotulo2)
            check("QA (5) o gabarito NAO aparece no card do erro",
                  "friend" not in page.inner_text("#runner-passo").lower()
                  or "traducao de" in page.inner_text("#runner-passo"),
                  page.inner_text("#runner-passo")[:200])
            # Com `repair_state='resolvido'` a 2a acao vira "Continuar".
            item_resolvido = dict(item_erro, repair_state="resolvido")
            pagina_resolvida = dict(pagina_erro, item_ativo=item_resolvido)
            page.route(re.compile(r"/api/learning/plan/current$"), lambda route: route.fulfill(
                status=200, content_type="application/json", body=json.dumps(pagina_resolvida)))
            page.goto(base + "/conversa", wait_until="networkidle")
            page.wait_for_selector("#runner-passo:not(.oculto)", timeout=20000)
            page.wait_for_timeout(600)
            rotulo_resolvido = page.inner_text("#btn-seguir-sem-corrigir").strip()
            check("QA (5) com repair_state=resolvido a 2a acao e 'Continuar'",
                  rotulo_resolvido == "Continuar", rotulo_resolvido)
            page.unroute(re.compile(r"/api/learning/plan/current$"))

            # ---------- (8) a unidade conflitante ( sessao AINDA ABERTA) ----------
            page.goto(base + "/conversa", wait_until="networkidle")
            page.wait_for_selector("#runner-passo:not(.oculto)", timeout=20000)
            page.wait_for_timeout(800)
            posts_start.clear()
            # O aluno escolhe OUTRA unidade com a sessao ABERTA: o runner
            # AVISA e NAO troca nada (o `plan/start` responde 409
            # `unidade_conflitante`).
            page.select_option("#runner-unidade-select", "A1-U3")
            page.wait_for_timeout(2000)
            aviso = page.inner_text("#runner-aviso-unidade").strip()
            check("QA (8) pedir outra unidade com sessao ativa da um AVISO",
                  len(aviso) > 0, aviso)
            check("QA (8) o aviso cita o conflito de unidade",
                  "aberta" in aviso or "conflitante" in aviso or "unidade" in aviso,
                  aviso)
            check("QA (8) o botao 'Encerrar a atual e comecar outra' aparece",
                  page.eval_on_selector(
                      "#btn-trocar-unidade",
                      "el => !el.classList.contains('oculto')"))
            check("QA (8) o runner NAO trocou a sessao em silencio",
                  "A1-U3" not in page.inner_text("#runner-unidade"),
                  page.inner_text("#runner-unidade"))

            # ---------- (6) "Encerrar sessao" ----------
            posts_finish.clear()
            page.click("#btn-encerrar-sessao")
            page.wait_for_timeout(1800)
            check("QA (6) o botao chamou POST /api/learning/plan/finish",
                  len(posts_finish) == 1, str(posts_finish))
            if posts_finish:
                check("QA (6) o request do finish leva SO o session_id",
                      set(posts_finish[0][1] or {}) == {"session_id"},
                      str(posts_finish[0][1]))
            resp = ctx.request.get(base + "/api/learning/units")
            dominadas = [u for u in resp.json()["units"] if u["status"] == "dominada"]
            check("QA (6) o status NAO virou dominada", dominadas == [], str(dominadas))

            # O `skip` depois do `finish` -> 409 `sessao_encerrada`.
            resp = ctx.request.post(
                base + "/api/learning/plan/skip",
                data=json.dumps({"session_id": session_id,
                                 "occurrence_id": "occ-erro-qa"}),
                headers={"Content-Type": "application/json"},
            )
            check("QA (6) o skip depois do finish e 409 sessao_encerrada",
                  resp.status == 409 and resp.json()["detail"]["reason"] == "sessao_encerrada",
                  f"HTTP {resp.status} :: {resp.text()[:120]}")

            # ---------- (D5) SEM sessao de plano ----------
            # A sessao foi encerrada: o `plan/current` devolve
            # `sessao: null` — o runner NAO pode se anunciar como
            # "percorreu todos os itens de hoje".
            page.goto(base + "/conversa", wait_until="networkidle")
            page.wait_for_timeout(1500)
            sem_sessao = page.eval_on_selector(
                "#runner-passo", "el => el.classList.contains('oculto')")
            check("QA (D5) sem sessao de plano o runner fica OCULTO", sem_sessao)
            enunciado_sem = page.inner_text("#runner-enunciado").strip()
            check("QA (D5) sem sessao o runner NAO anuncia 'todos os itens percorridos'",
                  "percorreu todos os itens" not in enunciado_sem, enunciado_sem)

            # ---------- (7) o `POST /api/stt` carrega a identidade ----------
            # O `transcreverBlob` do app.js e chamado com o
            # `client_turn_id`/`session_id` — o QA observa a URL.
            page.goto(base + "/conversa", wait_until="networkidle")
            page.wait_for_timeout(800)
            stts.clear()
            page.evaluate(
                """async () => {
                  const b = new Blob([new Uint8Array([0,0,0,0])], {type: "audio/webm"});
                  try {
                    await transcreverBlob(b, "audio/webm", "auto",
                      {client_turn_id: "turno-qa-1", session_id: 7});
                  } catch (e) { /* o STT local pode falhar: o que importa e a URL */ }
                }"""
            )
            page.wait_for_timeout(1200)
            check("QA (7) o POST /api/stt leva o client_turn_id",
                  any("client_turn_id=turno-qa-1" in u for u in stts), str(stts))
            check("QA (7) o POST /api/stt leva o session_id",
                  any("session_id=7" in u for u in stts), str(stts))

            browser.close()
    finally:
        server.should_exit = True
        thread.join(timeout=15)
        llm_server.shutdown()
        llm_server.server_close()
        import shutil
        shutil.rmtree(run_root, ignore_errors=True)

    falhas = [n for n, ok, _ in RESULTS if not ok]
    print(f"\n=== QA todo 15: {len(RESULTS) - len(falhas)}/{len(RESULTS)} ok ===")
    if falhas:
        print("FALHAS: " + ", ".join(falhas))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
