"""QA manual do todo 14 (Playwright, 390x844) — `/plano`: escada de
passos, status derivados, links, "Encerrar sessao" e o painel SRS com
DOIS modos.

Roda o backend REAL (uvicorn, na MESMA processo, para injetar o engine
de TTS falso) contra um DB TEMPORARIO e o mock LLM
(`tests/mock_llm_server.py`) — NUNCA o Ollama de producao. Nenhuma
porta de producao e' tocada (porta efemera do uvicorn).

Cenarios:
  1. a trilha mostra as 34 unidades, agrupadas por nivel, clicaveis e
     com o `can_do` visivel;
  2. o MOTIVO do status aparece como TEXTO (nao so cor);
  3. clicar numa unidade abre a escada com os 4 passos (`step_id`,
     `kind`, estado) e o `prompt_pt`;
  4. o nivel exibido vem do `/api/learning/level/insights` com a razao
     visivel;
  5. o editor de meta mostra 15 por default e salvar NAO altera o nivel
     (o nivel exibido continua o mesmo);
  6. "Encerrar sessao" chama `POST /api/learning/plan/finish` e o
     status exibido NAO vira `dominada`;
  7. o painel SRS em modo AUTOTESTE mostra SO a palavra em ingles (a
     traducao nao aparece no card) e o request leva
     `{response, opportunity_id}` (sem `grade`);
  8. o painel SRS em modo AUTO-RELATO mostra a traducao e o request
     leva SO `{grade}` (sem `response`);
  8b. o aviso do auto-relato SOBREVIVE a uma re-renderizacao do card
     (trocar de modo) e NUNCA e' o feedback do autoteste (e vice-versa);
  9. um item de `source='llm'` so oferece o auto-relato;
 10. a tela declara o desvio do piso de SRS (numero real + motivo, sem
     prometer 3).

Uso:
    python3 .omo/evidence/plano-estudo-real/qa_task14.py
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
            wf.setnchannels(1)
            wf.setsampwidth(2)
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
    run_root = Path(tempfile.mkdtemp(prefix="qa-task14-"))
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

            posts_srs = []
            posts_finish = []
            posts_attempts = []

            def on_request(req):
                if req.method != "POST":
                    return
                try:
                    corpo = req.post_data_json
                except Exception:
                    corpo = None
                if "/review" in req.url:
                    posts_srs.append((req.url, corpo))
                if "/plan/finish" in req.url:
                    posts_finish.append((req.url, corpo))
                if "/learning/attempts" in req.url:
                    posts_attempts.append((req.url, corpo))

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

            # Um nivel definido (para o insights ter faixa).
            resp = ctx.request.patch(
                base + "/api/learning/level", data=json.dumps({"nivel": "A1"}),
                headers={"Content-Type": "application/json"},
            )
            check("QA nivel definido", resp.status == 200, f"HTTP {resp.status}")

            # ---------- (1)(2) a trilha ----------
            page.goto(base + "/plano", wait_until="networkidle")
            page.wait_for_selector("#trilha-unidades [data-unit-id]", timeout=20000)
            itens = page.query_selector_all("#trilha-unidades li[data-unit-id]")
            check("QA (1) a trilha mostra as 34 unidades", len(itens) == 34,
                  f"{len(itens)} itens")

            botoes = page.query_selector_all("#trilha-unidades button[data-unit-id]")
            check("QA (1) cada unidade e clicavel (botao com data-unit-id)",
                  len(botoes) == 34, f"{len(botoes)} botoes")

            can_dos = page.query_selector_all("#trilha-unidades .trilha-can-do")
            check("QA (1) o can_do e visivel em cada unidade",
                  len(can_dos) == 34 and all(c.inner_text().strip() for c in can_dos),
                  f"{len(can_dos)} can_do")

            niveis = page.query_selector_all("#trilha-unidades li[data-nivel]")
            check("QA (1) a trilha e agrupada por nivel", len(niveis) == 5,
                  f"{len(niveis)} grupos")

            motivos = page.query_selector_all("#trilha-unidades .trilha-motivo")
            com_texto = [m for m in motivos if m.inner_text().strip()]
            check("QA (2) o MOTIVO do status aparece como TEXTO",
                  len(com_texto) == len(motivos) and len(motivos) == 34,
                  f"{len(com_texto)}/{len(motivos)} com texto")

            # ---------- (3) a escada de passos ----------
            # As DUAS rotas do servidor sao interceptadas com o
            # payload REAL delas:
            #
            # - `GET /api/learning/units/{unit_id}` (o DETALHE, do
            #   todo 8): devolve `step_id`, `tipo`, `ordem`,
            #   `prompt_pt`, `itens` e `estado` — **NAO** devolve o
            #   `kind` do passo;
            # - `GET /api/learning/units/{unit_id}/steps` (a ESCADA, do
            #   todo 7): devolve o `kind` do passo
            #   (`verificada`/`praticada`), o `can_do`, o `prompt_pt` e
            #   os `items` (sem gabarito).
            #
            # O `kind` que o aluno ve na tela tem que vir do `/steps`
            # (rotulo do servidor), nunca do detalhe (que nao o tem).
            def mock_detalhe(route):
                route.fulfill(
                    status=200,
                    content_type="application/json",
                    body=json.dumps({
                        "unit_id": "A1-U1",
                        "nivel": "A1",
                        "can_do": "Cumprimentar pessoas e me apresentar em inglês",
                        "status": "nao_iniciada",
                        "motivo": "nenhuma evidencia registrada",
                        "faltam": [],
                        "steps": [
                            {"step_id": "A1-U1-s1", "tipo": "reconhecer",
                             "ordem": 1,
                             "prompt_pt": "Reconhecer o significado das palavras da unidade.",
                             "itens": [{"item_id": "A1-U1-s1-i1",
                                        "kind": "verificada"}],
                             "estado": "pendente"},
                            {"step_id": "A1-U1-s2", "tipo": "construir",
                             "ordem": 2,
                             "prompt_pt": "Construir frases em inglês com as palavras da unidade.",
                             "itens": [{"item_id": "A1-U1-s2-i1",
                                        "kind": "verificada"}],
                             "estado": "em_andamento"},
                            {"step_id": "A1-U1-s3", "tipo": "produzir_apoiado",
                             "ordem": 3,
                             "prompt_pt": "Produzir com apoio: completar a frase modelo.",
                             "itens": [{"item_id": "A1-U1-s3-i1",
                                        "kind": "praticada"}],
                             "estado": "nao_verificavel"},
                            {"step_id": "A1-U1-s4", "tipo": "produzir_livre",
                             "ordem": 4,
                             "prompt_pt": "Produzir sem apoio: tarefa livre da unidade.",
                             "itens": [{"item_id": "A1-U1-s4-i1",
                                        "kind": "praticada"}],
                             "estado": "pendente"},
                        ],
                    }),
                )

            def mock_steps(route):
                route.fulfill(
                    status=200,
                    content_type="application/json",
                    body=json.dumps({
                        "unit_id": "A1-U1",
                        "steps": [
                            {"unit_id": "A1-U1", "nivel": "A1",
                             "can_do": "Cumprimentar pessoas e me apresentar em inglês",
                             "curriculum_version": 1,
                             "step_id": "A1-U1-s1", "tipo": "reconhecer",
                             "ordem": 1, "kind": "verificada",
                             "prompt_pt": "Reconhecer o significado das palavras da unidade.",
                             "items": [{"item_id": "A1-U1-s1-i1",
                                        "kind": "verificada",
                                        "prompt_pt": "Qual é a tradução de \"friend\"?"}]},
                            {"unit_id": "A1-U1", "nivel": "A1",
                             "can_do": "Cumprimentar pessoas e me apresentar em inglês",
                             "curriculum_version": 1,
                             "step_id": "A1-U1-s2", "tipo": "construir",
                             "ordem": 2, "kind": "verificada",
                             "prompt_pt": "Construir frases em inglês com as palavras da unidade.",
                             "items": [{"item_id": "A1-U1-s2-i1",
                                        "kind": "verificada",
                                        "prompt_pt": "Construa uma frase em inglês."}]},
                            {"unit_id": "A1-U1", "nivel": "A1",
                             "curriculum_version": 1,
                             "step_id": "A1-U1-s3", "tipo": "produzir_apoiado",
                             "ordem": 3, "kind": "praticada",
                             "prompt_pt": "Produzir com apoio: completar a frase modelo.",
                             "items": [{"item_id": "A1-U1-s3-i1",
                                        "kind": "praticada",
                                        "prompt_pt": "Complete a frase em inglês."}]},
                            {"unit_id": "A1-U1", "nivel": "A1",
                             "can_do": "Cumprimentar pessoas e me apresentar em inglês",
                             "curriculum_version": 1,
                             "step_id": "A1-U1-s4", "tipo": "produzir_livre",
                             "ordem": 4, "kind": "praticada",
                             "prompt_pt": "Produzir sem apoio: tarefa livre da unidade.",
                             "items": [{"item_id": "A1-U1-s4-i1",
                                        "kind": "praticada",
                                        "prompt_pt": "Produza uma frase em inglês."}]},
                        ],
                    }),
                )

            page.route(re.compile(r"/api/learning/units/A1-U1$"), mock_detalhe)
            page.route(re.compile(r"/api/learning/units/A1-U1/steps$"), mock_steps)

            page.click("#trilha-unidades button[data-unit-id='A1-U1']")
            page.wait_for_selector("#escada-passos li[data-step-id]", timeout=20000)
            passos = page.query_selector_all("#escada-passos li[data-step-id]")
            check("QA (3) a escada mostra os 4 passos", len(passos) == 4,
                  f"{len(passos)} passos")

            step_ids = [p.get_attribute("data-step-id") for p in passos]
            check("QA (3) os step_id sao os 4 da unidade",
                  step_ids == ["A1-U1-s1", "A1-U1-s2", "A1-U1-s3", "A1-U1-s4"],
                  str(step_ids))

            kinds = [p.get_attribute("data-step-kind") for p in passos]
            check("QA (3) cada passo traz o kind REAL do servidor",
                  kinds == ["verificada", "verificada", "praticada", "praticada"],
                  str(kinds))

            tipos_dom = [p.inner_text() for p in passos]
            check("QA (3) o rotulo 'Tipo:' mostra a etiqueta do servidor",
                  all(("Tipo: verificada" in t or "Tipo: praticada" in t)
                      for t in tipos_dom), str(tipos_dom))
            check("QA (3) o 'Tipo:' NUNCA fica vazio no DOM",
                  not any("Tipo: \n" in t or t.strip().endswith("Tipo:")
                          for t in tipos_dom), str(tipos_dom))

            estados = [p.get_attribute("data-step-estado") for p in passos]
            check("QA (3) cada passo traz o estado do servidor",
                  estados == ["pendente", "em_andamento", "nao_verificavel", "pendente"],
                  str(estados))

            prompts = page.query_selector_all("#escada-passos .escada-passo-prompt")
            check("QA (3) o prompt_pt de cada passo e visivel",
                  len(prompts) == 4 and all(x.inner_text().strip() for x in prompts),
                  f"{len(prompts)} prompts")

            # ---------- (3b) o cartao "Unidade atual" segue a unidade
            # escolhida (D4): clicar em OUTRA unidade da trilha tem que
            # trocar o objetivo e o status do cartao.
            unidades_api = {
                u["id"]: u for u in ctx.request.get(
                    base + "/api/learning/units").json()["units"]
            }
            titulo_a1u5 = unidades_api["A1-U5"]["titulo"]
            titulo_a1u1 = unidades_api["A1-U1"]["titulo"]

            page.click("#trilha-unidades button[data-unit-id='A1-U5']")
            page.wait_for_timeout(2000)
            objetivo = page.inner_text("#unidade-atual-objetivo").strip()
            status_unidade = page.inner_text("#unidade-atual-status").strip()
            check("QA (3b) o cartao 'Unidade atual' aponta para a unidade escolhida",
                  titulo_a1u5 in objetivo, objetivo)
            check("QA (3b) o status do cartao e o da unidade escolhida",
                  unidades_api["A1-U5"]["motivo"] in status_unidade,
                  status_unidade)
            # Volta para a A1-U1 para o resto do QA.
            page.click("#trilha-unidades button[data-unit-id='A1-U1']")
            page.wait_for_timeout(2000)
            objetivo_volta = page.inner_text("#unidade-atual-objetivo").strip()
            check("QA (3b) o cartao volta a falar da unidade escolhida (A1-U1)",
                  titulo_a1u1 in objetivo_volta, objetivo_volta)

            # ---------- (4) o nivel ----------
            # Espera o insights pintar o nivel (o `/plano` le o nivel de
            # `GET /api/learning/level/insights`).
            page.wait_for_function(
                "() => { const el = document.getElementById('nivel-atual');"
                " return el && el.textContent.trim() && "
                " el.textContent.trim() !== 'Carregando...'; }",
                timeout=15000,
            )
            nivel_tela = page.inner_text("#nivel-atual").strip()
            motivo_nivel = page.inner_text("#nivel-motivo").strip()
            check("QA (4) o nivel exibido vem do insights", "A1" in nivel_tela,
                  nivel_tela)
            check("QA (4) a razao do nivel e visivel", len(motivo_nivel) > 0,
                  motivo_nivel)

            # ---------- (5) a meta ----------
            meta_valor = page.input_value("#meta-dia-min")
            check("QA (5) o editor de meta mostra 15 por default", meta_valor == "15",
                  meta_valor)
            page.fill("#meta-dia-min", "20")
            page.click("#btn-salvar-meta")
            page.wait_for_timeout(1500)
            nivel_antes = page.inner_text("#nivel-atual").strip()
            check("QA (5) salvar a meta nao altera o nivel exibido",
                  nivel_antes == nivel_tela, f"{nivel_tela} -> {nivel_antes}")
            resp = ctx.request.get(base + "/api/learning/level/insights")
            insights = resp.json()
            check("QA (5) a faixa continua a mesma no servidor",
                  insights["nivel"] == "A1", str(insights.get("nivel")))

            # ---------- (6) "Encerrar sessao" ----------
            resp = ctx.request.get(base + "/api/learning/plan/today")
            plano = resp.json()
            resp = ctx.request.post(
                base + "/api/learning/plan/start",
                data=json.dumps({"plan_id": plano["plan_id"]}),
                headers={"Content-Type": "application/json"},
            )
            check("QA (6) a sessao do dia foi aberta", resp.status == 200,
                  resp.text()[:200])

            page.click("#btn-encerrar-sessao")
            page.wait_for_timeout(2000)
            check("QA (6) o botao chamou POST /api/learning/plan/finish",
                  len(posts_finish) == 1, str(posts_finish))
            check("QA (6) o request do finish leva SO o session_id",
                  posts_finish and set(posts_finish[0][1] or {}) == {"session_id"},
                  str(posts_finish))
            check("QA (6) o finish NAO usou a rota legada de attempts",
                  len(posts_attempts) == 0, str(posts_attempts))

            resp = ctx.request.get(base + "/api/learning/units")
            dominadas = [u for u in resp.json()["units"] if u["status"] == "dominada"]
            check("QA (6) o status exibido NAO virou dominada", dominadas == [],
                  str(dominadas))

            # ---------- (7)(8)(9) o painel SRS ----------
            # Uma palavra curada vencida + uma palavra do LLM.
            # A escrita e feita por uma conexao SEPARADA (o uvicorn
            # segura a propria): o `db.py` usa WAL + timeout.
            from app import db as _db

            user_id = _db.get_connection().execute(
                "SELECT id FROM users ORDER BY id ASC LIMIT 1"
            ).fetchone()["id"]
            _db.seed_unit_vocab(user_id, "A1-U1")
            _db.upsert_vocab(user_id, "workspace", pt="espaço de trabalho")
            conn = _db.get_connection()
            try:
                # `busy_timeout`: o uvicorn segura a conexao em alguns
                # momentos (o write lock espera em vez de falhar).
                conn.execute("PRAGMA busy_timeout = 10000")
                conn.execute(
                    "UPDATE vocab SET due_at = '2000-01-01T00:00:00+00:00' WHERE user_id = ?",
                    (int(user_id),),
                )
                conn.execute(
                    "UPDATE review_opportunities SET review_due_at = '2000-01-01T00:00:00+00:00'"
                    " WHERE user_id = ?",
                    (int(user_id),),
                )
                conn.commit()
            finally:
                conn.close()

            page.goto(base + "/plano#revisao", wait_until="networkidle")
            # De `/plano` para `/plano#revisao` e uma navegacao de MESMO
            # documento (o boot nao roda de novo): o reload e explicito.
            page.reload(wait_until="networkidle")
            page.wait_for_selector("#srs-painel:not(.oculto)", timeout=20000)
            page.wait_for_timeout(800)

            # O primeiro item da fila e a palavra curada (oportunidade).
            card = page.inner_text("#srs-cartao")
            traducoes = {v["en"]: v["pt"] for v in ctx.request.get(
                base + "/api/vocab/due").json()}
            vazamento = [pt for en, pt in traducoes.items() if pt and pt in card]
            check("QA (7) o card de autoteste nao revela a traducao",
                  not vazamento, f"vazou: {vazamento} :: card={card[:200]}")

            page.fill("#srs-resposta", "olá")
            posts_srs.clear()
            page.click("#btn-enviar-autoteste")
            page.wait_for_timeout(1500)
            check("QA (7) o autoteste mandou um POST de revisao", len(posts_srs) == 1,
                  str(posts_srs))
            if posts_srs:
                corpo = posts_srs[0][1] or {}
                check("QA (7) o autoteste mandou {response, opportunity_id} sem grade",
                      set(corpo) == {"response", "opportunity_id"}
                      and "grade" not in corpo, str(corpo))

            # (9) O FEEDBACK do acerto tem que PERMANECER VISIVEL depois
            # da submissao — a re-renderizacao do card (que avanca para
            # a proxima palavra) nao pode apaga-lo. Com a fila REAL (12
            # palavras) e' aqui que o bug aparecia.
            feedback_acerto = page.inner_text("#srs-feedback").strip()
            contador = page.inner_text("#srs-contador").strip()
            check("QA (9) o feedback do acerto esta VISIVEL depois da submissao",
                  bool(feedback_acerto), f"feedback={feedback_acerto!r}")
            check("QA (9) o feedback do acerto diz 'Acertou'",
                  "Acertou" in feedback_acerto, feedback_acerto)
            check("QA (9) o item avancou para a proxima palavra",
                  "2 de " in contador, contador)
            # (9) SOBREVIVENCIA: trocar de modo re-renderiza o card e o
            # feedback do acerto nao pode sumir.
            page.click("#btn-modo-auto-relato")
            page.wait_for_timeout(300)
            page.click("#btn-modo-autoteste")
            page.wait_for_timeout(300)
            feedback_acerto_depois = page.inner_text("#srs-feedback").strip()
            check("QA (9) o feedback do acerto SOBREVIVE a re-renderizacao",
                  bool(feedback_acerto_depois),
                  f"feedback={feedback_acerto_depois!r}")
            # Os DOIS canais nao se misturam: o feedback do autoteste
            # NUNCA e' o aviso do auto-relato.
            check("QA (9) o feedback do autoteste NAO e' o aviso do auto-relato",
                  "não vira evidência verificada" not in feedback_acerto_depois,
                  feedback_acerto_depois)

            # O auto-relato: o card mostra a traducao e manda SO {grade}.
            page.goto(base + "/plano#revisao", wait_until="networkidle")
            # De `/plano` para `/plano#revisao` e uma navegacao de MESMO
            # documento (o boot nao roda de novo): o reload e explicito.
            page.reload(wait_until="networkidle")
            page.wait_for_selector("#srs-painel:not(.oculto)", timeout=20000)
            page.wait_for_timeout(800)
            page.click("#btn-modo-auto-relato")
            page.wait_for_timeout(400)
            card_relato = page.inner_text("#srs-cartao")
            check("QA (8) o auto-relato mostra a traducao",
                  any(pt and pt in card_relato for pt in traducoes.values()),
                  card_relato[:200])
            posts_srs.clear()
            page.click("#srs-notas button[data-grade='4']")
            page.wait_for_timeout(1500)
            check("QA (8) o auto-relato mandou um POST de revisao", len(posts_srs) == 1,
                  str(posts_srs))
            if posts_srs:
                corpo = posts_srs[0][1] or {}
                check("QA (8) o auto-relato mandou SO {grade} (sem response)",
                      set(corpo) == {"grade"}, str(corpo))

            # (10) O aviso do auto-relato tem que PERMANECER VISIVEL: e'
            # a unica distincao visivel entre os dois canais SRS (esta
            # nota NAO vira evidencia verificada).
            feedback_relato = page.inner_text("#srs-feedback").strip()
            check("QA (10) o feedback do auto-relato esta VISIVEL",
                  bool(feedback_relato), f"feedback={feedback_relato!r}")
            check("QA (10) o auto-relato avisa que nao vira evidencia verificada",
                  "não vira evidência verificada" in feedback_relato,
                  feedback_relato)
            # (10) SOBREVIVENCIA: o aviso do auto-relato (a unica
            # distincao visivel entre os dois canais) tem que continuar
            # visivel depois de uma re-renderizacao do card (trocar de
            # modo). A fila REAL tem 12 palavras + 1 do LLM: o card
            # re-renderiza de verdade.
            contador_relato = page.inner_text("#srs-contador").strip()
            check("QA (10) o auto-relato avancou para a proxima palavra",
                  "2 de " in contador_relato, contador_relato)
            page.click("#btn-modo-autoteste")
            page.wait_for_timeout(300)
            page.click("#btn-modo-auto-relato")
            page.wait_for_timeout(300)
            feedback_relato_depois = page.inner_text("#srs-feedback").strip()
            check("QA (10) o aviso do auto-relato SOBREVIVE a re-renderizacao",
                  bool(feedback_relato_depois),
                  f"feedback={feedback_relato_depois!r}")
            check("QA (10) o aviso do auto-relato continua dizendo que nao vira evidencia",
                  "não vira evidência verificada" in feedback_relato_depois,
                  feedback_relato_depois)
            # Os DOIS canais nao se misturam: o aviso do auto-relato
            # NUNCA e' o feedback do autoteste.
            check("QA (10) o aviso do auto-relato NAO e' o feedback do autoteste",
                  "Acertou" not in feedback_relato_depois
                  and "Não é essa a tradução" not in feedback_relato_depois,
                  feedback_relato_depois)

            # (9) o item de `source='llm'` so oferece o auto-relato.
            page.goto(base + "/plano#revisao", wait_until="networkidle")
            # De `/plano` para `/plano#revisao` e uma navegacao de MESMO
            # documento (o boot nao roda de novo): o reload e explicito.
            page.reload(wait_until="networkidle")
            page.wait_for_selector("#srs-painel:not(.oculto)", timeout=20000)
            page.wait_for_timeout(800)
            # Avanca ate o item do LLM (o ultimo da fila: as curadas
            # sao as 12 da unidade A1-U1).
            for _ in range(20):
                desabilitado = page.eval_on_selector(
                    "#btn-modo-autoteste", "el => el.disabled === true"
                )
                if desabilitado:
                    break
                page.click("#btn-modo-auto-relato")
                page.click("#srs-notas button[data-grade='3']")
                page.wait_for_timeout(700)
            desabilitado = page.eval_on_selector(
                "#btn-modo-autoteste", "el => el.disabled === true"
            )
            check("QA (9) o item de source='llm' so oferece o auto-relato",
                  desabilitado, f"desabilitado={desabilitado}")

            # ---------- (10) o desvio do piso de SRS ----------
            # Com a meta em 9 min o dia so comporta 2 palavras (o piso
            # de 3 cede): a tela tem que declarar o numero REAL e o
            # motivo — e NAO prometer 3.
            resp = ctx.request.patch(
                base + "/api/learning/meta", data=json.dumps({"meta_dia_min": 9}),
                headers={"Content-Type": "application/json"},
            )
            check("QA (10) a meta do dia foi ajustada para 9 min",
                  resp.status == 200, f"HTTP {resp.status}")
            page.goto(base + "/plano", wait_until="networkidle")
            page.wait_for_timeout(1500)
            motivo = page.inner_text("#plano-motivo").strip()
            check("QA (10) a tela declara o numero real de palavras do dia",
                  re.search(r"hoje: \d+ palavra", motivo) is not None, motivo)
            check("QA (10) a tela declara o desvio do piso de 3 (motivo)",
                  "cede" in motivo or "não coube" in motivo, motivo)
            check("QA (10) a tela nao promete 3 palavras quando entregou menos",
                  ("3 palavras" not in motivo) or ("hoje: 3 palavras" in motivo),
                  motivo)
            check("QA (10) o numero real (2) aparece no texto renderizado",
                  "hoje: 2 palavras" in motivo, motivo)

            browser.close()
    finally:
        server.should_exit = True
        thread.join(timeout=15)
        llm_server.shutdown()
        llm_server.server_close()
        import shutil
        shutil.rmtree(run_root, ignore_errors=True)

    falhas = [n for n, ok, _ in RESULTS if not ok]
    print(f"\n=== QA todo 14: {len(RESULTS) - len(falhas)}/{len(RESULTS)} ok ===")
    if falhas:
        print("FALHAS: " + ", ".join(falhas))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
